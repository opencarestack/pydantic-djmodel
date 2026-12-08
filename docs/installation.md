# Installation and usage

Use Python 3.10 or later, Pydantic 2.10.6 or later in the 2.x series, and
Django 5.2 or 6.x. Django 6.0 requires Python 3.12 or later.

```bash
pip install "pydantic-djmodel>=0.2.0"
```

To install a specific commit from GitHub, use its commit SHA:

```bash
pip install "pydantic-djmodel @ git+https://github.com/hiperhealth/pydantic-djmodel.git@<commit-sha>"
```

## Add a model to your app

In `records/models.py`, where `records` is listed in your Django project's
`INSTALLED_APPS`:

```python
from pydantic import BaseModel, Field
from pydantic_djmodel.core import pydantic_to_django


class RecordSchema(BaseModel):
    title: str
    score: float | None = None
    tags: list[str] = Field(default_factory=list)


Record = pydantic_to_django(RecordSchema, "Record", __name__)
```

Call the factory once at module scope. Passing `__name__` lets Django infer
the app from the module. For a module outside the app, pass
`app_label="records"` explicitly and make sure your app loads the generated
model during startup.

```bash
python manage.py check
python manage.py makemigrations records
python manage.py migrate
```

In `python manage.py shell`:

```python
from records.models import Record, RecordSchema

data = RecordSchema(title="First record", tags=["example"])
saved = Record.objects.create(**data.model_dump(mode="json"))
assert Record.objects.get(pk=saved.pk).tags == ["example"]
```

## Field mapping

| Pydantic annotation | Django field |
| --- | --- |
| `str` | `CharField(max_length=255)` |
| `int` | `IntegerField` |
| `float` | `FloatField` |
| `bool` | `BooleanField` |
| Collections, nested values, heterogeneous unions, and other types | `JSONField` |

`T | None` and `Optional[T]` use the field for `T` with database nulls
enabled. A heterogeneous union that includes `None` uses a nullable JSON
field. Django receives declared defaults and zero-argument, migration-serializable
factories such as `list` and `dict`. JSON field defaults and factory return
values must be JSON-compatible. Factories that need validated data cannot
be used on a schema passed to the converter.

Field names are converted to snake case. If a field changes names during
conversion, pass its Django name explicitly when calling the ORM.
Django keeps its own primary key. Use a Pydantic alias such as `id` on an
`external_id` field when you control the schema. For an existing schema,
pass a `field_names` mapping from Pydantic names to Django field names.
For example, use `{"id": "fhir_id"}` to store a FHIR identifier separately.
Use the same mapping for fields with double underscores, such as
`{"status__ext": "status_ext"}`.

Validate the input with Pydantic and serialize nested values with
`model_dump(mode="json")` before writing JSON fields. Pydantic validators
and constraints are applied during Pydantic validation.

## Discover models from a package

One `register()` call in your Django app's `models.py` discovers the schemas,
generates the Django models, and registers their relationships.

```python
from pydantic_djmodel import register

fhir_models = register("fhir.resources", __name__)
```

`register()` accepts a package or module import path, or a list of paths.
The return value maps generated classes by name, such as
`fhir_models["Patient"]`. With `fhir.resources` 8.x the root scans the
concrete resources defined in R5. The same rule applies to individual
R5 modules such as `fhir.resources.patient`. Embedded backbone elements,
complex datatypes and contained resources are stored as JSON in the parent
row. The root scan skips the bundled historical releases.
Exclusions accept a bare class name such as `AuditEvent`, a fully qualified
class name such as
`fhir.resources.patient.Patient`, or a fully qualified module or
subpackage path. The scan skips excluded module trees.

Root-level models keep their class names. Models in subpackages get the
relative subpackage prefix. Keep the same discovery
roots across migrations to preserve generated model names. The registry
normalizes field names and prefixes Django's reserved names with `pydantic_`,
so the FHIR `id` is stored in `pydantic_id` alongside Django's primary key.

An annotation referring to a registered Pydantic class becomes a
`ForeignKey`. A list of one registered class becomes a `ManyToManyField`.
The registry also reads FHIR reference metadata when `fhir.resources` is
installed. Single-target references resolve within their FHIR release.
Polymorphic references and references to excluded models use JSON.
FHIR canonical values keep their scalar mapping.
Generated foreign keys protect linked rows from deletion. Assign resolved
Django rows or their primary keys when saving a relationship.

### Update generated models

After upgrading the schema package or changing the registry selection, run
`python manage.py makemigrations records` and review the new migration.
Django compares the generated models with the schema recorded in previous
migrations. Pydantic-only changes, such as validators that do not change a
generated Django field, require no schema migration. Use
`python manage.py makemigrations --check --dry-run` in CI to detect missing
migrations.

If a previous migration registered the entire FHIR package, the narrower
R5 selection can generate `DeleteModel` operations for embedded types and
older releases. Review those operations and migrate any data you need before
applying them.

If a JSON field with stored references is becoming a relationship, stage
the change so a data migration can resolve those references to local rows.
Adding or removing a model from discovery can create or drop its table.
Review the generated operations before running `python manage.py migrate`.

## Declare relationships in a single model

Pass Django fields in `field_overrides`, keyed by the original Pydantic
field name. Use a lazy `app_label.ModelName` target when models may be
generated in either order. For example, use this override for a schema
with an `organization` field.

```python
from django.db import models

field_overrides = {
    "organization": models.ForeignKey(
        "records.Organization", on_delete=models.PROTECT, null=True
    ),
}
Member = pydantic_to_django(
    MemberSchema, "Member", __name__, field_overrides=field_overrides
)
```

## Upgrade from 0.1.0

Pass the consuming model module or an app label when generating a model.
Generate and review Django migrations before applying them to existing data.
Fields with annotations that exclude `None` now generate non-nullable
columns. Backfill existing null values before enforcing the new constraints.
