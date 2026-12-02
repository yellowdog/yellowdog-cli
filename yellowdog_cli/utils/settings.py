"""
Configuration and environment constants: the default URL, the YD_*
environment variable names, name prefixes and separators, supported Python
versions, and the schema families. Other constants live by concern:
exit_codes.py (ExitCode), limits.py, variable_syntax.py, output_style.py,
entity_names.py and property_names.py (the PROP_* names).
"""

DEFAULT_URL = "https://api.yellowdog.ai"
# The data client's prefix where none is set, and so {{dataClient.prefix}}'s
DEFAULT_DATA_CLIENT_PREFIX = "{{namespace}}/{{tag}}"

# Reported when a required configuration property is absent from every
# source, by each of load_config.py's section loaders.
MISSING_CONFIG_DATA = "Missing configuration data"

# Environment variables
YD_KEY = "YD_KEY"
YD_SECRET = "YD_SECRET"
YD_NAMESPACE = "YD_NAMESPACE"
YD_TAG = "YD_TAG"
YD_URL = "YD_URL"
YD_REQUEST_TIMEOUT = "YD_REQUEST_TIMEOUT"
YD_DATA_CLIENT = "YD_DATA_CLIENT"
YD_DATA_CLIENT_BUCKET = "YD_DATA_CLIENT_BUCKET"
YD_DATA_CLIENT_PREFIX = "YD_DATA_CLIENT_PREFIX"
YD_DATA_CLIENT_REMOTE = "YD_DATA_CLIENT_REMOTE"
YD_ENV_VAR_PREFIX = "YD_VAR_"
# The values an on/off environment variable reads as off, in any case and
# with any space around them (an unset or empty one is off too)
ENV_OFF_VALUES = frozenset({"0", "false", "no", "off"})
# Tab completion's Platform lookups (yd-completion) are on unless this is off
YD_COMPLETION_LOOKUPS = "YD_COMPLETION_LOOKUPS"
# Set to 1 by a program running 'yd usage' (Commander's Usage Explorer): the
# fetch's progress written to standard error as plain lines beginning
# USAGE_PROGRESS_PREFIX, 'waiting' and then 'received <bytes>', whatever the
# output settings, for it to read as they come
USAGE_PROGRESS_LINES = "YD_USAGE_PROGRESS_LINES"
USAGE_PROGRESS_PREFIX = "yd-usage-progress:"
# '.env' values override the environment's when this is set and not off
YD_ENV_OVERRIDE = "YD_ENV_OVERRIDE"
# Alternative env.var names
YD_KEY_ALT = "YD_API_KEY_ID"
YD_SECRET_ALT = "YD_API_KEY_SECRET"
YD_URL_ALT = "YD_API_URL"

# The MCP server's name to its clients (yellowdog_cli/mcp/)
MCP_SERVER_NAME = "yellowdog-cli"

# The shapes of the cloud providers' own image IDs, matched whole: an image
# value of one of these that names no Image Family or Group is passed on
# without a word, being plainly what it was meant to be
PROVIDER_IMAGE_ID_PATTERNS = (
    r"ami-[0-9a-f]{8,17}",  # AWS
    r"(market|gallery):.+",  # Azure, as the Platform takes them
    r"/subscriptions/.+",  # Azure resource IDs
    r"projects/[^/]+/global/images/.+",  # GCP
    r"ocid1\.image\..+",  # OCI
)

# yd-doctor
PYTHON_MIN_VERSION = (
    3,
    10,
)  # must match pyproject.toml's requires-python; a test holds them together
PYTHON_MAX_TESTED_VERSION = (3, 14)
PYPI_PROJECT_URL = "https://pypi.org/pypi/yellowdog-cli/json"

# Prepended by format_yd_name() to a name that doesn't start with a letter.
# The underscore is what makes the prefix visible as a prefix: bare 'yd' merges
# into the name it is fixing, so 'yd2024-run' reads as a name the user chose.
NAME_START_PREFIX = "yd_"
NAMESPACE_PREFIX_SEPARATOR = "/"
RCLONE_PREFIX = "rclone:"
# The prefix every Attribute Definition an account defines has; the
# Platform's own have none, and cannot be changed
USER_ATTRIBUTE_PREFIX = "user."

# The specification families yd-schema knows, in utils/specs/schema.py's
# Family order. Carried here, as a plain tuple, rather than imported from
# specs/schema.py: that module reaches into the installed SDK and compiles
# fastjsonschema at class-definition time, and command_registry.py (which
# needs these values for --list's choices) is imported by every command's
# parse and by yellowdog_cli/mcp/tools.py, which must stay SDK-free.
# tests/test_spec_schema.py holds this to Family.
SCHEMA_FAMILIES: tuple[str, ...] = (
    "work-requirement",
    "worker-pool",
    "compute-requirement",
    "resources",
    "node-actions",
    "config",
)

# The Cloud Info service's RAM is in MiB; yd-cloud-info's '--ram' and tables
# are in GiB
MIB_PER_GIB = 1024
# The sub-region the Cloud Info service gives a price that applies to the
# whole region, as every on-demand price does
CLOUD_INFO_NO_SUB_REGION = "N/A"
# The region the Cloud Info service gives a price that applies in every one of
# its provider's regions, as all of OCI's do
CLOUD_INFO_NO_REGION = "N/A"

# The characters no Windows file name may hold, besides the path separators:
# a ':' would even make 'results/a:b.txt' the drive-relative path 'a:b.txt'
WINDOWS_RESERVED_CHARACTERS = '<>:"|?*'

# The configuration file read when none is named: in the current directory,
# else the user's own, CONFIG_FILE_NAME under USER_CONFIG_DIRECTORY in
# $XDG_CONFIG_HOME (~/.config without it, on every platform; paths.py)
CONFIG_FILE_NAME = "config.toml"
USER_CONFIG_DIRECTORY = "yellowdog"
XDG_CONFIG_HOME = "XDG_CONFIG_HOME"

# The user's cache directory, USER_CACHE_DIRECTORY under $XDG_CACHE_HOME
# where it is set, else the platform's own: ~/Library/Caches on macOS,
# %LOCALAPPDATA% (its own 'Cache' beneath) on Windows, ~/.cache elsewhere
# (paths.py). What the CLI keeps there is rebuilt when it is gone
USER_CACHE_DIRECTORY = "yellowdog-cli"
XDG_CACHE_HOME = "XDG_CACHE_HOME"
LOCAL_APP_DATA = "LOCALAPPDATA"

# What a resubmitted Work Requirement's name takes after the original's:
# '<name>-resubmit-<n>'
RESUBMIT_SUFFIX = "-resubmit-"
