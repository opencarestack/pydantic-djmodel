# Release notes

## 0.3.0

- Select schemas for [automatic model discovery](installation.md#select-schemas)
  with `base_model`, `exclude`, and module exports. Discovery skips abstract
  classes and unbound generic templates.
- Customize reference resolution with `resolve_reference`. Review the
  [migration guidance](installation.md#update-generated-models) when upgrading
  an existing registry, especially for FHIR references.

## 0.2.0

- Generate models inside the consuming Django app, with standard migrations.
- Preserve scalar types, optional fields, and common defaults. Use JSON fields
  for JSON-compatible structured data.
- Test the installed wheel on Django 5.2 and the latest Django 6.x release.

Review the [upgrade guide](installation.md#upgrade-from-010) before migrating
models created with 0.1.0.
