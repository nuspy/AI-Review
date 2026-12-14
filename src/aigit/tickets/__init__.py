"""Integrazione con i sistemi di ticket (Jira Cloud e Data Center per primi). Ogni azione verso il sistema richiede l'approvazione umana."""
from .base import Comment, Issue, TicketError, TicketProvider, Transition  # noqa: F401
