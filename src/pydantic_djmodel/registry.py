"""Discover Pydantic schemas and generate Django models as a graph."""

from collections.abc import Callable, Iterable, Iterator
from importlib import import_module
from inspect import isabstract
from pkgutil import iter_modules
from sys import modules as imported_modules
from types import ModuleType, UnionType
from typing import Annotated, Union, get_args, get_origin

from django.db import models
from pydantic import BaseModel
from pydantic.fields import FieldInfo

from pydantic_djmodel.core import camel_to_snake, pydantic_to_django

ReferenceResolver = Callable[[FieldInfo, object], str | None]


def _excluded(path: str, excluded: frozenset[str]) -> bool:
    return any(
        path == item or path.startswith(f'{item}.') for item in excluded
    )


def _modules(name: str, excluded: frozenset[str]) -> Iterator[ModuleType]:
    if _excluded(name, excluded):
        return
    module = import_module(name)
    yield module
    for child in iter_modules(getattr(module, '__path__', ()), f'{name}.'):
        yield from _modules(child.name, excluded)


def _module_schemas(
    module: ModuleType, base_model: type[BaseModel], excluded: frozenset[str]
) -> Iterator[type[BaseModel]]:
    exports = vars(module).get('__all__')
    names = exports if exports is not None else vars(module)
    for name in names:
        if name in excluded or f'{module.__name__}.{name}' in excluded:
            continue
        if exports is None and (
            name.startswith('_') or not name.isidentifier()
        ):
            continue
        # A package may list submodules in __all__ before importing them.
        # The package walk visits those separately.
        value = getattr(module, name, None)
        if not isinstance(value, type) or not issubclass(value, base_model):
            continue
        if (
            value is base_model
            or isabstract(value)
            or value.__pydantic_generic_metadata__['parameters']
        ):
            continue
        if exports is None and value.__module__ != module.__name__:
            continue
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
    if hasattr(imported_modules.get(module_name), '__path__'):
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


class ModelRegistry:
    """Collect schemas from import paths and build related Django models."""

    def __init__(
        self, *, resolve_reference: ReferenceResolver | None = None
    ) -> None:
        self._resolve_reference = resolve_reference
        self._schemas: dict[str, type[BaseModel]] = {}
        self._local_names: dict[type[BaseModel], str] = {}

    @property
    def schemas(self) -> dict[str, type[BaseModel]]:
        """Return the discovered schemas by fully qualified Python name."""
        return self._schemas.copy()

    def discover(
        self,
        package: str,
        *,
        base_model: type[BaseModel] = BaseModel,
        exclude: str | Iterable[str] = (),
    ) -> 'ModelRegistry':
        """Collect public, concrete schemas in an importable module tree.

        Exclude bare class names, fully qualified class names, or fully
        qualified module or package names. Entire excluded modules and
        packages are skipped during the scan. Select strict subclasses of
        base_model. Each module's __all__ can explicitly select local
        schemas and re-exports. Without it, collect public local definitions.
        """
        excluded = frozenset(
            (exclude,) if isinstance(exclude, str) else exclude
        )
        for module in _modules(package, excluded):
            for schema in _module_schemas(module, base_model, excluded):
                origin = schema.__module__
                key = f'{origin}.{schema.__qualname__}'
                if schema.__name__ in excluded or _excluded(key, excluded):
                    continue
                self._schemas[key] = schema
                if origin == package or origin.startswith(f'{package}.'):
                    # A re-export must not rename an existing model/table.
                    parent = _namespace(schema)[len(package) + 1 :]
                    prefix = ''.join(
                        part[:1].upper() + part[1:]
                        for part in parent.replace('.', '_').split('_')
                    )
                    self._local_names.setdefault(
                        schema, f'{prefix}{schema.__name__}'
                    )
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
        names = {
            schema: self._local_names.get(schema, schema.__name__)
            for schema in self._schemas.values()
        }
        for key, schema in sorted(self._schemas.items()):
            name = names[schema].lower()
            if name in registered:
                raise ValueError(
                    f'{registered[name]} and {key} map to the same Django '
                    f'model name {names[schema]!r}'
                )
            registered[name] = key
            namespaces.setdefault(_namespace(schema), {})[schema.__name__] = (
                schema
            )

        generated: dict[str, type[models.Model]] = {}
        for schema in sorted(names, key=names.__getitem__):
            name = names[schema]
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
                field_overrides=self._relationships(schema, candidates, names),
            )
        return generated

    def _relationships(
        self,
        schema: type[BaseModel],
        candidates: dict[str, type[BaseModel]],
        names: dict[type[BaseModel], str],
    ) -> dict[str, models.Field]:
        overrides: dict[str, models.Field] = {}
        for name, field in schema.model_fields.items():
            annotation, multiple, nullable = _relation_type(field)
            target: type[BaseModel] | None = None
            if isinstance(annotation, type) and annotation in names:
                target = annotation
            elif self._resolve_reference is not None:
                target_name = self._resolve_reference(field, annotation)
                if target_name is not None:
                    target = candidates.get(target_name)
            if target is None:
                continue
            # Lazy same-app names let Django resolve forward links and cycles.
            related = names[target]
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
    base_model: type[BaseModel] = BaseModel,
    exclude: str | Iterable[str] = (),
    resolve_reference: ReferenceResolver | None = None,
    app_label: str | None = None,
) -> dict[str, type[models.Model]]:
    """Discover schemas and register their related models in a Django app.

    Call from the app's ``models.py`` with ``__name__``. Pass a package or
    module import path, or an iterable of paths. Exclude class names or
    qualified class, module, and package paths. Return the generated models
    by class name. Use base_model to select a schema hierarchy. An optional
    resolve_reference(field, annotation) can name a target schema in the
    same namespace for a field without a directly registered model type.
    """
    paths = [packages] if isinstance(packages, str) else sorted(set(packages))
    excluded = (exclude,) if isinstance(exclude, str) else tuple(exclude)
    registry = ModelRegistry(resolve_reference=resolve_reference)
    for path in paths:
        registry.discover(path, base_model=base_model, exclude=excluded)
    return registry.build(module_name, app_label=app_label)
