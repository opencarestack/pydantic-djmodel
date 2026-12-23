# Installation and usage

Use Python 3.10 or later, Pydantic 2.10.6 or later in the 2.x series, and
Django 5.2 or 6.x. Django 6.0 requires Python 3.12 or later.

```bash
pip install "pydantic-djmodel>=0.3.0"
```

To install a specific commit from GitHub, use its commit SHA:

```bash
pip install "pydantic-djmodel @ git+https://github.com/opencarestack/pydantic-djmodel.git@<commit-sha>"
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
For example, use `{"id": "external_id"}` to store an external identifier separately.
Use the same mapping for fields with double underscores, such as
`{"status__ext": "status_ext"}`.

Validate the input with Pydantic and serialize nested values with
`model_dump(mode="json")` before writing JSON fields. Pydantic validators
and constraints are applied during Pydantic validation.

## Discover models from a package

To generate related models automatically, put the Pydantic schemas in a
separate module such as `records/schemas.py`.

```python
from pydantic import BaseModel


class Author(BaseModel):
    name: str


class Book(BaseModel):
    title: str
    author: Author
```

In `records/models.py`, call `register()` once. Django discovers the generated
classes during app loading. Binding them to module names also lets other
modules import them directly.

```python
from pydantic_djmodel import register

registered = register("records.schemas", __name__)
Author = registered["Author"]
Book = registered["Book"]
```

Run the same `check`, `makemigrations records`, and `migrate` commands as
above. Django creates two tables with a foreign key from `Book` to `Author`.
Pass the saved Django instance as `author=author` or its primary key as
`author_id=author.pk`. A nested Pydantic dump would give Django a dictionary
instead.

```python
from records import schemas
from records.models import Author, Book

data = schemas.Book(title="Earthsea", author={"name": "Ursula"})
author = Author.objects.create(**data.author.model_dump())
book = Book.objects.create(title=data.title, author=author)
assert Book.objects.get(pk=book.pk).author.name == "Ursula"
```

### Select schemas

Discovery walks each requested package recursively. In a module without
`__all__`, it selects public, locally defined schemas. Ordinary imports and
wildcard imports alone do not register external schemas. If a module defines
`__all__`, discovery uses that module's export list, including explicit
re-exports. An empty list selects nothing from that module. Each submodule
has its own export policy.

Re-exporting a class under an alias selects the original class. A class
discovered through several paths gets one Django model. In-package definitions
keep their subpackage prefix, and external schemas keep their class name.

Pass a versioned package’s import path to select that version. If the
current version lives at the root, exclude historical subpackages explicitly.

For example, suppose `records.schemas` defines an `Entity` base class,
concrete entities such as `Order`, and embedded value types. Register the
entities in the current version with this configuration.

```python
from pydantic_djmodel import register
from records.schemas import Entity

registered = register(
    "records.schemas",
    __name__,
    base_model=Entity,
    exclude=["records.schemas.legacy"],
)
Order = registered["Order"]
```

`base_model` selects strict subclasses. Discovery skips the selected base,
Python abstract classes, and generic templates with unbound type parameters.
A concrete model can still have concrete subclasses and its own table.
To omit an instantiable shared parent, pass it as `base_model`, leave it out
of the defining module's `__all__`, or exclude it explicitly.

`exclude` accepts bare class names, fully qualified class names, and module
or package paths. The registry skips excluded trees when walking a package
and rejects re-exports whose defining path is excluded. You can also pass a list of module paths to
`register()`.

A field annotated with a registered model becomes a `ForeignKey`. A list
of that model becomes a `ManyToManyField`. Embedded models outside the
selection use JSON. If your package represents references with custom
types or metadata, supply `resolve_reference(field, annotation)`. It
receives a Pydantic `FieldInfo` and the type after optional and list wrappers
are unpacked. Return the registered schema's class name in the same Python
namespace, or `None` to keep the default field mapping. Unregistered targets
also use the default mapping.

Root-level models keep their class names. Models in subpackages get a
prefix derived from the relative subpackage path. Keep the same discovery
roots across migrations to preserve model names. The registry prefixes
reserved Django field names with `pydantic_`, including `pydantic_id`.

### Update generated models

For example, add `tags: list[str] = []` to the Pydantic `Book` class in
`records/schemas.py`. Leave `records/models.py` unchanged.

```bash
python manage.py makemigrations records
# Review the AddField operation in records/migrations/.
python manage.py migrate
python manage.py makemigrations --check --dry-run
```

Existing books get an empty list. Commit the migration alongside the schema
change. Django rebuilds the model classes at startup, but only the migration
commands write migration files and update the database.

After upgrading the schema package or changing the registry selection, run
`python manage.py makemigrations records` and review the new migration.
Django compares the generated models with the schema recorded in previous
migrations. Pydantic-only changes, such as validators that do not change a
generated Django field, require no schema migration. Use
`python manage.py makemigrations --check --dry-run` in CI to detect missing
migrations.

When upgrading an existing app, review `CreateModel` and `DeleteModel`
operations for modules with `__all__` or previously registered base classes.
Move any data you need before applying a migration that drops a table.

If an existing project relied on automatic FHIR reference mapping, pass
an explicit resolver before generating the next migration. The
[R5 integration test](https://github.com/opencarestack/pydantic-djmodel/blob/main/tests/fhir_migration_integration.py)
shows the package, base class, exclusions and resolver used for that dataset.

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
