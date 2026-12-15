"""DEPRECATED Container data validation.

Container data are not validated against json schemas anymore. Functions
are kept for backwards compatibility and do nothing.

"""
import warnings

from ayon_core.lib import Logger

log = Logger.get_logger(__name__)


class ValidationError(Exception):
    """DEPRECATED Kept for backwards compatibility, is never raised."""


class SchemaError(Exception):
    """DEPRECATED Kept for backwards compatibility, is never raised."""


def validate(data, schema=None):
    """DEPRECATED Validation of container data is not supported anymore.

    The function does nothing.

    Arguments:
        data (dict): JSON-compatible data
        schema (str): DEPRECATED Name of schema. Now included in the data.

    """
    # TODO remove after 2027/03/15 (deprecated since 2026/12/15)
    msg = (
        "Function 'ayon_core.pipeline.schema.validate' is deprecated"
        " and does not validate anything."
    )
    log.warning(msg)
    warnings.warn(msg, DeprecationWarning, stacklevel=2)
