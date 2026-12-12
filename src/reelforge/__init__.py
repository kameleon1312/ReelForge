"""ReelForge - agent AI do produkcji i publikacji treści social media."""

__version__ = "3.1.0"

from .netssl import use_system_certificates as _use_system_certificates

_use_system_certificates()  # przed importem bibliotek sieciowych (edge-tts tworzy kontekst SSL przy imporcie)
