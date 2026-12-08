"""Migrate top-level R5 resources in a fresh Django process."""

from pathlib import Path

import django

from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import connection, models

from tests.fhir_models import discover_fhir_models

FHIR_APP = 'fhir_catalog'


def _check_orm_relationships() -> None:
    organization_model = apps.get_model(FHIR_APP, 'Organization')
    patient_model = apps.get_model(FHIR_APP, 'Patient')
    appointment_model = apps.get_model(FHIR_APP, 'Appointment')

    organization = organization_model.objects.create(pydantic_id='org-1')
    contacts = [{'name': {'family': 'Example'}}]
    address = [{'city': 'Recife'}]
    contained = [{'resourceType': 'Organization', 'id': 'local-org'}]
    patient = patient_model.objects.create(
        pydantic_id='patient-1',
        managing_organization=organization,
        contact=contacts,
        address=address,
        contained=contained,
    )
    patient.refresh_from_db()
    assert patient.managing_organization == organization
    assert patient.contact == contacts
    assert patient.address == address
    assert patient.contained == contained
    for name in ('contact', 'address', 'contained'):
        assert isinstance(
            patient_model._meta.get_field(name), models.JSONField
        )

    old = appointment_model.objects.create(status='booked', participant=[])
    new = appointment_model.objects.create(status='booked', participant=[])
    new.replaces.add(old)
    reloaded = appointment_model.objects.get(pk=new.pk)
    assert list(reloaded.replaces.all()) == [old]
    assert not old.replaces.exists()

    # Check the constraints in SQLite after applying the real migrations.
    patient_field = patient_model._meta.get_field('managing_organization')
    replaces = appointment_model._meta.get_field('replaces')
    through = replaces.remote_field.through
    with connection.cursor() as cursor:
        patient_constraints = connection.introspection.get_constraints(
            cursor, patient_model._meta.db_table
        )
        assert any(
            item['columns'] == [patient_field.column]
            and item['foreign_key']
            == (
                organization_model._meta.db_table,
                organization_model._meta.pk.column,
            )
            for item in patient_constraints.values()
        )
        join_constraints = connection.introspection.get_constraints(
            cursor, through._meta.db_table
        )
        assert (
            sum(
                item['foreign_key']
                == (
                    appointment_model._meta.db_table,
                    appointment_model._meta.pk.column,
                )
                for item in join_constraints.values()
            )
            == 2
        )


def _configure_fhir_app(*, all_models: bool) -> None:
    package = Path(FHIR_APP)
    migrations_dir = package / 'migrations'
    migrations_dir.mkdir(parents=True)
    (package / '__init__.py').touch()
    (migrations_dir / '__init__.py').touch()
    packages = (
        'fhir.resources'
        if all_models
        else [
            f'fhir.resources.{module}'
            for module in (
                'appointment',
                'observation',
                'organization',
                'patient',
            )
        ]
    )
    (package / 'models.py').write_text(
        'from fhir.resources.resource import Resource\n'
        'from pydantic_djmodel import register\n'
        'from tests.fhir_models import R5_EXCLUDE, r5_reference_target\n'
        f'register({packages!r}, __name__, base_model=Resource, '
        'exclude=R5_EXCLUDE, resolve_reference=r5_reference_target)\n',
        encoding='utf-8',
    )
    settings.INSTALLED_APPS = [FHIR_APP]
    settings.MIGRATION_MODULES = {}


def main(*, all_models: bool) -> None:
    """Generate and apply standard migrations, then check the stored data."""
    _configure_fhir_app(all_models=all_models)
    django.setup()
    catalog = apps.get_app_config(FHIR_APP)
    live_models = list(catalog.get_models())
    names = {model.__name__ for model in live_models}
    if all_models:
        assert names == {schema.__name__ for schema in discover_fhir_models()}
        assert {'Binary', 'Bundle', 'Parameters', 'Patient'} <= names
    else:
        assert names == {
            'Appointment',
            'Observation',
            'Organization',
            'Patient',
        }

    call_command('check')
    call_command('makemigrations', FHIR_APP, interactive=False, verbosity=1)
    assert list((Path(FHIR_APP) / 'migrations').glob('0*.py'))
    call_command('migrate', verbosity=1)
    call_command(
        'makemigrations', FHIR_APP, check=True, dry_run=True, verbosity=0
    )

    expected_tables = {
        model._meta.db_table
        for model in catalog.get_models(include_auto_created=True)
    }
    assert expected_tables == {
        name
        for name in connection.introspection.table_names()
        if name.startswith(f'{FHIR_APP}_')
    }

    count = sum(
        isinstance(field, (models.ForeignKey, models.ManyToManyField))
        for model in live_models
        for field in model._meta.get_fields()
    )
    observation = catalog.get_model('Observation')
    assert isinstance(observation._meta.get_field('subject'), models.JSONField)
    assert isinstance(
        observation._meta.get_field('instantiates_canonical'), models.CharField
    )
    _check_orm_relationships()
    print(
        f'Migrated {len(live_models)} FHIR models with {count} relationships.'
    )
