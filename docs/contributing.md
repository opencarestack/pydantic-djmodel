# Contributing

Fork the [upstream repository](https://github.com/opencarestack/pydantic-djmodel)
and create a working branch from its `main` branch. The package lives in
`src/pydantic_djmodel`, and the sample Django app lives in `tests`.

Activate the Conda environment before installing with Poetry. The installed
commands are available directly in that environment.

```bash
conda env create --file conda/dev.yaml
conda activate pydantic-djmodel
POETRY_VIRTUALENVS_CREATE=false poetry install
pre-commit install
pre-commit run --all-files
pytest
mkdocs build --strict
poetry build
```

The pytest suite creates an SQLite database and checks both migration
generation and an ORM write and read. Open issues and pull requests in the
[upstream repository](https://github.com/opencarestack/pydantic-djmodel).

## Release

Manually dispatch the Release workflow from `main` in
`opencarestack/pydantic-djmodel`. Pushes and pull requests do not publish.
If semantic-release selects a new version, Poetry builds the wheel and
source archive for that version.

The existing release path uses the `PYPI_TOKEN` secret. To switch to
[PyPI Trusted Publishing](https://docs.pypi.org/trusted-publishers/adding-a-publisher/),
a maintainer must first configure the following.

1. Create a GitHub environment named `pypi` and restrict it to `main`.
2. In the PyPI project's Publishing settings, add a GitHub publisher with
   owner `opencarestack`, repository `pydantic-djmodel`, workflow filename
   `release.yaml`, and environment `pypi`.
3. Set the GitHub repository variable `PYPI_TRUSTED_PUBLISHING` to `true`.
   The dedicated publish job will upload the built distributions using
   GitHub's identity token. Poetry skips its own upload in this mode.
4. After a successful release, verify the new version in a fresh environment
   outside the checkout using the [installation example](installation.md).
   Retire the old PyPI token and remove its GitHub secret.

### Commit message format

**semantic-release** uses the commit messages to determine the consumer impact
of changes in the codebase. Following formalized conventions for commit
messages, **semantic-release** automatically determines the next
[semantic version](https://semver.org) number, generates a changelog and
publishes the release.

By default, **semantic-release** uses
[Angular Commit Message Conventions](https://github.com/angular/angular/blob/master/CONTRIBUTING.md#-commit-message-format).
The commit message format can be changed with the `preset` or `config` options\_
of the
[@semantic-release/commit-analyzer](https://github.com/semantic-release/commit-analyzer#options)
and
[@semantic-release/release-notes-generator](https://github.com/semantic-release/release-notes-generator#options)
plugins.

Tools such as [commitizen](https://github.com/commitizen/cz-cli) or
[commitlint](https://github.com/conventional-changelog/commitlint) can be used
to help contributors and enforce valid commit messages.

The table below shows which commit message gets you which release type when
`semantic-release` runs (using the default configuration):

| Commit message                                                 | Release type     |
| -------------------------------------------------------------- | ---------------- |
| `fix(pencil): stop graphite breaking when pressure is applied` | Fix Release      |
| `feat(pencil): add 'graphiteWidth' option`                     | Feature Release  |
| `perf(pencil): remove graphiteWidth option`                    | Chore            |
| `feat(pencil)!: The graphiteWidth option has been removed`     | Breaking Release |

Note: For a breaking change release, uses `!` at the end of the message prefix.

source:
<https://github.com/semantic-release/semantic-release/blob/master/README.md#commit-message-format>

As this project uses the `squash and merge` strategy, ensure to apply the commit
message format to the PR's title.
