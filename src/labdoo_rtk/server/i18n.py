"""Server translations. English is the source text; German is in i18n_de.

    from .i18n import _
    _("Wipe drives…")
    _("{n} device(s)", n=3)

The language is set once at start (set_language); changing it needs a
restart. "" follows the system language.
"""

import locale
import logging
import os

log = logging.getLogger(__name__)

LANGUAGES = {"en": "English", "de": "Deutsch"}
_lang = "en"
_table = {}


def system_language():
    """ "de" for a German system, otherwise "en"."""
    names = []
    try:
        from PySide6.QtCore import QLocale

        names.append(QLocale.system().name())
        names += list(QLocale.system().uiLanguages())
    except Exception:
        log.debug("Qt locale could not be read", exc_info=True)
    names += [os.environ.get(k, "") for k in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")]
    try:
        names.append(locale.getlocale()[0] or "")
    except (ValueError, TypeError):
        pass
    for n in names:
        n = (n or "").lower()
        if n.startswith(("de", "german")):
            return "de"
        if n and n[:2].isalpha() and n not in ("c", "posix", "c.utf-8"):
            return "en"
    return "en"


def set_language(code):
    """code: "en", "de" or "" (system). Returns the language in use."""
    global _lang, _table
    lang = code if code in LANGUAGES else system_language()
    if lang == "de":
        from .i18n_de import DE

        _table = DE
    else:
        _table = {}
    _lang = lang
    return lang


def language():
    return _lang


def _(text, **kw):
    """Translated text; {name} placeholders are filled from kw."""
    out = _table.get(text, text)
    return out.format(**kw) if kw else out
