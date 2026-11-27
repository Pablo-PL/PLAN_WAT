"""
conftest.py – wspólna konfiguracja pytest.

Automatycznie dodaje katalog główny projektu do sys.path,
żeby moduły (models, sync, scraper, …) były importowalne bez instalacji.
"""
import sys
from pathlib import Path

# Insert project root so `import models` works without `pip install -e .`
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
