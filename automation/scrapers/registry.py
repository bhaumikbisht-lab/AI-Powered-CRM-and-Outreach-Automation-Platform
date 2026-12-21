
"""
Approved Scraper Registry (BE-22).

Maps validated source keys to their respective Scraper implementation classes.
Fetches only enabled sources (is_enabled = TRUE) from the sources
database table via fetch_enabled_sources, mapping each to its scraper class.
"""

import importlib
import logging
import os
from typing import Dict, List, Optional, Tuple, Type

import psycopg

from automation.scrapers.base import BaseScraper

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Static approved-source registry
# ---------------------------------------------------------------------------

_SCRAPER_CLASS_MAP: Dict[str, Optional[Type[BaseScraper]]] = {
    "internshala": None,    # BE-25
    "naukri": None,         # BE-26
    "apna": None,           # BE-27
    "workindia": None,      # BE-28
    "shine": None,          # BE-29
    "hackathons": None,     # BE-30
    "college_tpo": None,    # BE-31
    "startups": None,       # BE-32
    "timesjobs": None,      # BE-72
    "instahyre": None,      # BE-70
    "hirist": None,         # BE-69
    "freshersworld": None,  # BE-73
}


# ---------------------------------------------------------------------------
# Scraper module paths
# ---------------------------------------------------------------------------

_SCRAPER_MODULES = {
    "hirist": "automation.scrapers.sources.hirist",
    "timesjobs": "automation.scrapers.sources.timesjobs",
    "freshersworld": "automation.scrapers.sources.freshersworld",
}


class SourceConfigurationError(ValueError):
    """
    Raised when a source key is unrecognised, disabled, or not approved
    for execution.
    """


# ---------------------------------------------------------------------------
# Module loading
# ---------------------------------------------------------------------------

def _load_scraper_module(source_id: str) -> None:
    """Import an implemented scraper module so it can self-register."""
    module_name = _SCRAPER_MODULES.get(source_id)

    if module_name and _SCRAPER_CLASS_MAP[source_id] is None:
        importlib.import_module(module_name)


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def _get_database_url() -> str:
    """Returns the DATABASE_URL connection string."""
    url = os.environ.get("DATABASE_URL")

    if not url:
        raise SourceConfigurationError(
            "DATABASE_URL environment variable is not set. "
            "Cannot fetch source status from the database."
        )

    return url


def fetch_enabled_sources(conn: psycopg.Connection) -> Dict[str, dict]:
    """
    Returns a mapping of source_id to source details
    for rows where is_enabled = TRUE.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, base_url, is_enabled, status
            FROM sources
            WHERE is_enabled = TRUE
            ORDER BY id;
            """
        )
        rows = cur.fetchall()

    return {
        row[0]: {
            "name": row[1],
            "base_url": row[2],
            "is_enabled": row[3],
            "status": row[4],
        }
        for row in rows
    }


def _validate_and_resolve(
    key: str,
    source_id: str,
    db_conn: psycopg.Connection,
) -> Tuple[Type[BaseScraper], str]:
    """Validates a source and resolves its scraper class and base URL."""

    db_sources = fetch_enabled_sources(db_conn)

    if key not in db_sources:
        raise SourceConfigurationError(
            f"Source '{source_id}' is approved in the registry but has no "
            "corresponding row in the sources database table."
        )

    row = db_sources[key]

    if row["status"] != "healthy":
        raise SourceConfigurationError(
            f"Source '{source_id}' has status '{row['status']}' "
            "and cannot be executed."
        )

    _load_scraper_module(key)

    scraper_cls = _SCRAPER_CLASS_MAP[key]

    if scraper_cls is None:
        raise NotImplementedError(
            f"Source '{source_id}' is approved and enabled, but its scraper "
            "class has not been implemented yet."
        )

    return scraper_cls, row["base_url"]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def is_source_approved(source_id: str) -> bool:
    """Returns True if source_id is present in the static registry."""
    return source_id.lower() in _SCRAPER_CLASS_MAP


def get_scraper_class(
    source_id: str,
    conn: Optional[psycopg.Connection] = None,
) -> Type[BaseScraper]:
    """Resolves a source key to its concrete scraper class."""

    key = source_id.lower()

    if key not in _SCRAPER_CLASS_MAP:
        raise SourceConfigurationError(
            f"Source '{source_id}' is not in the approved scraper registry."
        )

    if conn is not None:
        scraper_cls, _ = _validate_and_resolve(key, source_id, conn)
    else:
        database_url = _get_database_url()

        with psycopg.connect(database_url) as live_conn:
            scraper_cls, _ = _validate_and_resolve(
                key, source_id, live_conn
            )

    return scraper_cls


def load_registry_from_db(conn: psycopg.Connection) -> Dict[str, dict]:
    """
    Returns approved, enabled, healthy sources with registered scraper classes.
    """

    db_sources = fetch_enabled_sources(conn)
    registry: Dict[str, dict] = {}

    for source_id in _SCRAPER_MODULES:
        _load_scraper_module(source_id)

    for source_id, scraper_cls in _SCRAPER_CLASS_MAP.items():

        if scraper_cls is None:
            logger.debug(
                "Approved source '%s' has no registered scraper class yet.",
                source_id,
            )
            continue

        if source_id not in db_sources:
            logger.warning(
                "Approved source '%s' is not present in the database "
                "with is_enabled=TRUE.",
                source_id,
            )
            continue

        row = db_sources[source_id]

        if row["status"] != "healthy":
            logger.warning(
                "Approved source '%s' has status '%s'.",
                source_id,
                row["status"],
            )
            continue

        registry[source_id] = {
            "name": row["name"],
            "base_url": row["base_url"],
            "status": row["status"],
            "scraper_cls": scraper_cls,
        }

        logger.debug(
            "Live registry: loaded source '%s' (scraper=%s).",
            source_id,
            scraper_cls.__name__,
        )

    logger.info(
        "load_registry_from_db: %d runnable sources out of %d approved.",
        len(registry),
        len(_SCRAPER_CLASS_MAP),
    )

    return registry


def register_scraper(
    source_id: str,
    scraper_cls: Type[BaseScraper],
) -> None:
    """Registers a scraper class for an approved source."""

    key = source_id.lower()

    if key not in _SCRAPER_CLASS_MAP:
        raise SourceConfigurationError(
            f"Cannot register scraper for '{source_id}': "
            "the source key is not in the approved registry."
        )

    if not (
        isinstance(scraper_cls, type)
        and issubclass(scraper_cls, BaseScraper)
    ):
        raise TypeError(
            f"scraper_cls must be a subclass of BaseScraper, "
            f"got {scraper_cls!r}"
        )

    _SCRAPER_CLASS_MAP[key] = scraper_cls

    logger.info(
        "Registered scraper class %s for source '%s'.",
        scraper_cls.__name__,
        key,
    )


def run_scraper(
    source_id: str,
    conn: Optional[psycopg.Connection] = None,
) -> List[Dict]:
    """Validates and executes the requested scraper."""

    key = source_id.lower()

    if key not in _SCRAPER_CLASS_MAP:
        raise SourceConfigurationError(
            f"Source '{source_id}' is not in the approved scraper registry."
        )

    if conn is not None:
        scraper_cls, base_url = _validate_and_resolve(
            key, source_id, conn
        )
    else:
        database_url = _get_database_url()

        with psycopg.connect(database_url) as live_conn:
            scraper_cls, base_url = _validate_and_resolve(
                key, source_id, live_conn
            )

    logger.info(
        "run_scraper: launching %s for source '%s' at %s.",
        scraper_cls.__name__,
        key,
        base_url,
    )

    instance = scraper_cls(
        source_id=key,
        base_url=base_url,
    )

    return instance.run()


# ---------------------------------------------------------------------------
# Register implemented source scrapers
# ---------------------------------------------------------------------------

from automation.scrapers.sources.instahyre import InstahyreScraper  # noqa: E402

register_scraper("instahyre", InstahyreScraper)
