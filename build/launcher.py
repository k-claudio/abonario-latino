"""Ponto de entrada do executável (PyInstaller): o programa usa imports relativos e roda como pacote."""
import sys

from app.main import main

sys.exit(main())
