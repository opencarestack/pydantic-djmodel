"""Discover Pydantic schemas and generate Django models as a graph."""

from collections.abc import Iterable, Iterator
from importlib import import_module
from pkgutil import iter_modules
from sys import modules as imported_modules
from types import ModuleType, UnionType
from typing import Annotated, Union, get_args, get_origin

from django.db import models
from pydantic import BaseModel
from pydantic.fields import FieldInfo

from pydantic_djmodel.core import camel_to_snake, pydantic_to_django


def _modules(name: str, excluded: frozenset[str]) -> Iterator[ModuleType]:
    if any(name == path or name.startswith(f'{path}.') for path in excluded):
        return
    module = import_module(name)
    yield module
    for child in iter_modules(getattr(module, '__path__', ()), f'{name}.'):
        # fhir.resources 8.x ships R5 in the root and older releases in
        # separate packages, each with its own Resource hierarchy.
        if name == 'fhir.resources' and child.ispkg:
            continue
        yield from _modules(child.name, excluded)


def _defined_schemas(module: ModuleType) -> Iterator[type[BaseModel]]:
    base: type[BaseModel] = BaseModel
    if module.__package__ == 'fhir.resources':
        base = import_module('fhir.resources.resource').Resource
        # The generated Python classes for these abstract R5 definitions
        # are instantiable, so inspect.isabstract() cannot distinguish them.
        if module.__name__.rsplit('.', 1)[-1] in {
            'resource',
            'domainresource',
            'canonicalresource',
            'metadataresource',
        }:
            return
    for value in vars(module).values():
        if (
            isinstance(value, type)
            and value.__module__ == module.__name__
            and issubclass(value, base)
        ):
            yield value


def _field_names(schema: type[BaseModel]) -> dict[str, str]:
    names = {}
    for field in schema.model_fields:
        name = '_'.join(
            part for part in camel_to_snake(field).split('_') if part
        )
        if name in {'id', 'objects'} or hasattr(models.Model, name):
            name = f'pydantic_{name}'
        names[field] = name
    return names


def _namespace(schema: type[BaseModel]) -> str:
    module_name = schema.__module__
    if hasattr(imported_modules[module_name], '__path__'):
        return module_name
    return module_name.rpartition('.')[0]


def _without_annotation(annotation: object) -> object:
    if get_origin(annotation) is Annotated:
        return get_args(annotation)[0]
    return annotation


def _relation_type(field: FieldInfo) -> tuple[object, bool, bool]:
    annotation = _without_annotation(field.annotation)
    nullable = field.default is None
    if get_origin(annotation) in (Union, UnionType):
        members = get_args(annotation)
        non_null = [member for member in members if member is not type(None)]
        nullable = nullable or len(non_null) != len(members)
        if len(non_null) == 1:
            annotation = _without_annotation(non_null[0])
    items = get_args(annotation)
    multiple = get_origin(annotation) is list and len(items) == 1
    if multiple:
        annotation = _without_annotation(items[0])
    return annotation, multiple, nullable


def _fhir_target(
    field: FieldInfo,
    annotation: object,
    namespace: str,
    candidates: dict[str, type[BaseModel]],
) -> type[BaseModel] | None:
    # FHIR uses custom types for references and for embedded data. Only a
    # Reference with one concrete resource target becomes a database link.
    if namespace != 'fhir.resources' and not namespace.startswith(
        'fhir.resources.'
    ):
        return None
    metadata = field.json_schema_extra
    if not isinstance(metadata, dict):
        return None
    targets = metadata.get('enum_reference_types')
    if not isinstance(targets, list) or len(targets) != 1:
        return None
    target = targets[0]
    if not isinstance(target, str) or target in {'Resource', 'DomainResource'}:
        return None
    if annotation is not import_module(f'{namespace}.fhirtypes').ReferenceType:
        return None
    return candidates.get(target)


class ModelRegistry:
    """Collect schemas from import paths and build related Django models."""

    def __init__(self) -> None:
        self._schemas: dict[str, type[BaseModel]] = {}
        self._names: dict[type[BaseModel], str] = {}

    @property
    def schemas(self) -> dict[str, type[BaseModel]]:
        """Return the discovered schemas by fully qualified Python name."""
        return self._schemas.copy()

    def discover(
        self, package: str, *, exclude: str | Iterable[str] = ()
    ) -> 'ModelRegistry':
        """Collect schemas defined in an importable module or package tree.

        Exclude bare class names, fully qualified class names, or fully
        qualified module or package names. Entire excluded modules and
        packages are skipped during the scan. The fhir.resources 8.x root
        discovers concrete R5 resources.
        """
        excluded = frozenset(
            (exclude,) if isinstance(exclude, str) else exclude
        )
        for module in _modules(package, excluded):
            relative = module.__name__[len(package) + 1 :]
            parent = (
                relative
                if hasattr(module, '__path__')
                else relative.rpartition('.')[0]
            )
            prefix = ''.join(
                part[:1].upper() + part[1:]
                for part in parent.replace('.', '_').split('_')
            )
            for value in _defined_schemas(module):
                key = f'{module.__name__}.{value.__qualname__}'
                if value.__name__ in excluded or key in excluded:
                    continue
                self._schemas[key] = value
                self._names.setdefault(value, f'{prefix}{value.__name__}')
        return self

    def build(
        self, module_name: str, *, app_label: str | None = None
    ) -> dict[str, type[models.Model]]:
        """Register Django models and return them by generated class name.

        Call once from the consuming Django application's models module.
        Use the same discovery roots when generating future migrations.
        """
        registered: dict[str, str] = {}
        namespaces: dict[str, dict[str, type[BaseModel]]] = {}
        for key, schema in sorted(self._schemas.items()):
            name = self._names[schema].lower()
            if name in registered:
                raise ValueError(
                    f'{registered[name]} and {key} map to the same Django '
                    f'model name {self._names[schema]!r}'
                )
            registered[name] = key
            namespaces.setdefault(_namespace(schema), {})[schema.__name__] = (
                schema
            )

        generated: dict[str, type[models.Model]] = {}
        for schema in sorted(
            self._schemas.values(), key=self._names.__getitem__
        ):
            name = self._names[schema]
            namespace = _namespace(schema)
            candidates = namespaces[namespace]
            if not schema.__pydantic_complete__:
                schema.model_rebuild(
                    raise_errors=False, _types_namespace=candidates
                )
            generated[name] = pydantic_to_django(
                schema,
                name,
                module_name,
                app_label=app_label,
                field_names=_field_names(schema),
                field_overrides=self._relationships(
                    schema, namespace, candidates
                ),
            )
        return generated

    def _relationships(
        self,
        schema: type[BaseModel],
        namespace: str,
        candidates: dict[str, type[BaseModel]],
    ) -> dict[str, models.Field]:
        overrides: dict[str, models.Field] = {}
        for name, field in schema.model_fields.items():
            annotation, multiple, nullable = _relation_type(field)
            target: type[BaseModel] | None
            if isinstance(annotation, type) and issubclass(
                annotation, BaseModel
            ):
                target = annotation
            else:
                target = _fhir_target(field, annotation, namespace, candidates)
            if target is None or target not in self._names:
                continue
            # Lazy same-app names let Django resolve forward links and cycles.
            related = self._names[target]
            blank = nullable or not field.is_required()
            if multiple:
                overrides[name] = models.ManyToManyField(
                    related,
                    blank=blank,
                    related_name='+',
                    symmetrical=False,
                    swappable=False,
                )
            else:
                overrides[name] = models.ForeignKey(
                    related,
                    on_delete=models.PROTECT,
                    null=nullable,
                    blank=blank,
                    related_name='+',
                    swappable=False,
                )
        return overrides


def register(
    packages: str | Iterable[str],
    module_name: str,
    *,
    exclude: str | Iterable[str] = (),
    app_label: str | None = None,
) -> dict[str, type[models.Model]]:
    """Discover schemas and register their related models in a Django app.

    Call from the app's ``models.py`` with ``__name__``. Pass a package or
    module import path, or an iterable of paths. Exclude class names or
    qualified class, module, and package paths. Return the generated models
    by class name.
    """
    paths = [packages] if isinstance(packages, str) else sorted(set(packages))
    excluded = (exclude,) if isinstance(exclude, str) else tuple(exclude)
    registry = ModelRegistry()
    for path in paths:
        registry.discover(path, exclude=excluded)
    return registry.build(module_name, app_label=app_label)
