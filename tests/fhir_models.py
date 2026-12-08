"""Discover FHIR schemas and adapt their names for Django tests."""

from importlib import import_module
from pkgutil import iter_modules

import fhir.resources

from fhir.resources.canonicalresource import CanonicalResource
from fhir.resources.domainresource import DomainResource
from fhir.resources.fhirtypes import ReferenceType
from fhir.resources.metadataresource import MetadataResource
from fhir.resources.resource import Resource
from pydantic import BaseModel
from pydantic.fields import FieldInfo
from pydantic_djmodel.core import camel_to_snake

R5_ABSTRACT_RESOURCES = (
    Resource,
    DomainResource,
    CanonicalResource,
    MetadataResource,
)
# Version 8.x puts R5 in the root and older releases in subpackages.
R5_EXCLUDE = (
    'fhir.resources.R4B',
    'fhir.resources.STU3',
    *(schema.__name__ for schema in R5_ABSTRACT_RESOURCES),
)


def r5_reference_target(field: FieldInfo, annotation: object) -> str | None:
    """Read the single-target metadata of an R5 Reference field."""
    metadata = field.json_schema_extra
    if annotation is not ReferenceType or not isinstance(metadata, dict):
        return None
    targets = metadata.get('enum_reference_types')
    if (
        isinstance(targets, list)
        and len(targets) == 1
        and isinstance(targets[0], str)
    ):
        return targets[0]
    return None


def schema_id(schema: type[BaseModel]) -> str:
    """Return a stable ID for a collected FHIR model."""
    return f'{schema.__module__}.{schema.__name__}'.removeprefix(
        'fhir.resources.'
    )


def discover_fhir_models() -> list[type[BaseModel]]:
    """Find concrete resources in the installed R5 package for comparison."""
    schemas: set[type[BaseModel]] = set()
    package = fhir.resources
    for entry in iter_modules(package.__path__, f'{package.__name__}.'):
        if entry.ispkg:
            continue
        module = import_module(entry.name)
        schemas.update(
            value
            for value in vars(module).values()
            if isinstance(value, type) and issubclass(value, Resource)
        )
    schemas.difference_update(R5_ABSTRACT_RESOURCES)
    assert schemas, 'No R5 resources were discovered'
    return sorted(schemas, key=schema_id)


def fhir_field_names(schema: type[BaseModel]) -> dict[str, str]:
    """Adapt FHIR fields that conflict with Django naming rules."""
    names = {}
    for name in schema.model_fields:
        if name in {'id', 'check'}:
            # Keep Django's primary key and model system-check method.
            names[name] = f'fhir_{name}'
        elif '__' in name:
            names[name] = camel_to_snake(name).replace('__', '_')
    return names
