# pydantic-djmodel

Generate a Django ORM model from a Pydantic v2 schema. Use the generated model
in an installed Django app and manage its tables with standard Django migrations.

## Install

```bash
pip install "pydantic-djmodel>=0.2.0"
```

## Generate a model

In the `models.py` of an app listed in `INSTALLED_APPS`:

```python
from pydantic import BaseModel, Field
from pydantic_djmodel.core import pydantic_to_django


class RecordSchema(BaseModel):
    title: str
    score: float | None = None
    tags: list[str] = Field(default_factory=list)


Record = pydantic_to_django(RecordSchema, "Record", __name__)
```

Run `python manage.py makemigrations` and `python manage.py migrate`.
Then save data with the Django ORM:

```python
from records.models import Record, RecordSchema  # Replace records with your app.

data = RecordSchema(title="First record", tags=["example"])
record = Record.objects.create(**data.model_dump(mode="json"))
```

## Generate related models from a package

In your app's `models.py`, pass an installed package name to the registry.

```python
from pydantic_djmodel import register

register("fhir.resources", __name__)
```

With `fhir.resources` 8.x, this discovers the concrete top-level FHIR R5
resources automatically. Embedded values such as patient contacts and
addresses stay in JSON fields. References with one registered target
become Django relationships. Use Django's migration commands to create the
tables.

See [the installation and usage guide](https://github.com/hiperhealth/pydantic-djmodel/blob/main/docs/installation.md)
for field mappings, defaults, and upgrading from 0.1.0.

## License

MIT. Created with [SciCookie](https://github.com/osl-incubator/scicookie).
