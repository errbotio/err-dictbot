err-dictbot
===========

*This is a plugin package for [errbot](https://errbot.io/)
providing **DictBot** (query word definitions via dict.org and run Google battles)
and **BeerBot** (search beers via BreweryDB).*


Installation
------------

### Using Errbot's `!repos install`

Execute `!repos install errbotio/err-dictbot`.

### Using `pip` (entry point package)

```bash
pip install git+https://github.com/errbotio/err-dictbot.git
```

Errbot will automatically discover both `DictBot` and `BeerBot` via the `errbot.plugins` entry points.


Usage
-----

Execute `!help DictBot` or `!help BeerBot` to get an overview of available commands.

To use `BeerBot`, configure your BreweryDB API token first:

```text
!config BeerBot {'BREWERY_DB_TOKEN': 'your-api-token'}
```

### Examples

```text
!define cat
!define human
!battle toto vs titi
!beer pale ale
```


Testing & Development
---------------------

Requires Python 3.12 or newer.

1. Create a virtual environment and install the plugin with development dependencies:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install ".[dev]"
   ```

2. Run the test suite:

   ```bash
   pytest -v
   ```

3. Run linting, import sorting, and formatting checks (or install the git pre-commit hook):

   ```bash
   ruff check .
   ruff format --check .
   ```

   To run checks automatically before every commit:

   ```bash
   pre-commit install
   pre-commit run --all-files
   ```
