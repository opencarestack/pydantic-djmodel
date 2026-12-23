# pydantic-djmodel

Generate a Django ORM model from a Pydantic v2 schema. Use the generated model
in an installed Django app and manage its tables with standard Django migrations.

## Install

```bash
pip install "pydantic-djmodel>=0.3.0"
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

For automatic discovery, define your schemas in `records/schemas.py`.

```python
from pydantic import BaseModel


class Author(BaseModel):
    name: str


class Book(BaseModel):
    title: str
    author: Author
```

Register them once in `records/models.py`.

```python
from pydantic_djmodel import register

registered = register("records.schemas", __name__)
Author = registered["Author"]
Book = registered["Book"]
```

Django discovers both models during app startup. `Book.author` is a foreign
key to `Author`. After adding or changing a schema, run
`python manage.py makemigrations records`, review and commit the migration,
then run `python manage.py migrate`. The consuming app owns the migrations.

See [the installation and usage guide](https://github.com/opencarestack/pydantic-djmodel/blob/main/docs/installation.md)
for field mappings, defaults, and upgrading from 0.1.0.

## License

MIT. Created with [SciCookie](https://github.com/osl-incubator/scicookie).
