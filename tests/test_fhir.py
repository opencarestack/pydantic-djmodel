"""Test the Django models produced from installed FHIR schemas."""

import os
import subprocess
import sys

from pathlib import Path

import pytest

from django.db import migrations, models
from django.db.migrations.state import ModelState
from django.db.migrations.writer import MigrationWriter
from django.test.utils import isolate_apps
from fhir.resources.medication import Medication
from pydantic import BaseModel
from pydantic_djmodel.core import camel_to_snake, pydantic_to_django

from tests.fhir_models import discover_fhir_models, fhir_field_names, schema_id


@pytest.mark.parametrize('schema', discover_fhir_models(), ids=schema_id)
def test_fhir_model_schema(schema: type[BaseModel]) -> None:
    """Preserve every FHIR field and generate a valid Django migration."""
    overrides = fhir_field_names(schema)
    with isolate_apps():
        model = pydantic_to_django(
            schema, schema.__name__, app_label='tests', field_names=overrides
        )
        assert not model.check()
        assert isinstance(model._meta.pk, models.AutoField)

        state = ModelState.from_model(model)
        expected = {
            overrides.get(name, camel_to_snake(name))
            for name in schema.model_fields
        }
        assert len(state.fields) == len(schema.model_fields) + 1
        assert set(state.fields) == expected | {'id'}

        migration = migrations.Migration('0001_initial', 'tests')
        migration.operations = [
            migrations.CreateModel(state.name, list(state.fields.items()))
        ]
        source = MigrationWriter(migration).as_string()
        compile(source, filename='<fhir-migration>', mode='exec')


def test_fhir_medication() -> None:
    """Validate synthetic data and preserve scalar and nested FHIR values."""
    medication_model = pydantic_to_django(
        Medication,
        'FHIRMedication',
        __name__,
        field_names=fhir_field_names(Medication),
    )

    fields = medication_model._meta
    assert isinstance(fields.get_field('fhir_id'), models.CharField)
    assert fields.get_field('fhir_id').null
    assert isinstance(fields.get_field('status'), models.CharField)
    assert isinstance(fields.get_field('code'), models.JSONField)

    resource = Medication.model_validate(
        {
            'id': 'sample-1',
            'status': 'active',
            'code': {'text': 'Example product'},
        }
    ).model_dump(mode='json')
    record = medication_model(
        fhir_id=resource['id'],
        status=resource['status'],
        code=resource['code'],
    )
    record.full_clean()
    assert record.pk is None
    assert record.fhir_id == 'sample-1'
    assert record.status == 'active'
    assert record.code == {'text': 'Example product'}


def _run_fhir_migrations(tmp_path: Path, *, all_models: bool) -> None:
    env = os.environ.copy()
    env['DJANGO_SETTINGS_MODULE'] = 'tests.settings'
    root = str(Path(__file__).resolve().parents[1])
    paths = [root, env['PYTHONPATH']] if env.get('PYTHONPATH') else [root]
    env['PYTHONPATH'] = os.pathsep.join(paths)

    subprocess.run(
        [
            sys.executable,
            '-u',
            '-c',
            'from tests.fhir_migration_integration import main; '
            f'main(all_models={all_models!r})',
        ],
        cwd=tmp_path,
        env=env,
        check=True,
    )


def test_fhir_models_migrate_together(tmp_path: Path) -> None:
    """Migrate an explicit selection of R5 modules."""
    _run_fhir_migrations(tmp_path, all_models=False)


@pytest.mark.skipif(
    os.environ.get('RUN_FULL_FHIR_MIGRATIONS') != '1',
    reason='Full standard migration run is exercised in dedicated CI',
)
def test_full_fhir_standard_migrations(tmp_path: Path) -> None:
    """Migrate every automatically discovered R5 resource together."""
    _run_fhir_migrations(tmp_path, all_models=True)
