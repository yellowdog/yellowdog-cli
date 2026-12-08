"""
Resource type names (a resource specification's 'resource', and the
resource types yd-create and yd-remove report) and entity type names (the
CLI's arguments for yd-list and the action commands).
"""

# The package of the Platform's model types, as an object's 'type' names it
# ('co.yellowdog.platform.model.ConfiguredWorkerPool')
PLATFORM_MODEL_PACKAGE = "co.yellowdog.platform.model"

# Resource type names for create/remove
RESOURCE_PROPERTY_NAME = "resource"
RN_ADD_APPLICATION_REQUEST = "AddApplicationRequest"
RN_ALLOWANCE = "Allowance"
RN_APPLICATION = "Application"
# The accessor type a Keyring gives an Application granted access to it
KEYRING_ACCESSOR_APPLICATION = "Application"
RN_CONFIGURED_POOL = "ConfiguredWorkerPool"
RN_CREDENTIAL = "Credential"
RN_EXTERNAL_USER = "ExternalUser"
RN_GROUP = "Group"
RN_IMAGE = "MachineImage"
RN_IMAGE_FAMILY = "MachineImageFamily"
RN_IMAGE_GROUP = "MachineImageGroup"
RN_INTERNAL_USER = "InternalUser"
RN_KEYRING = "Keyring"
RN_NAMESPACE = "Namespace"
RN_NAMESPACE_POLICY = "NamespacePolicy"
RN_NUMERIC_ATTRIBUTE_DEFINITION = "NumericAttributeDefinition"
# A Worker Pool that is not a Configured one: its type, never a
# specification resource (a Provisioned Worker Pool is provisioned)
RN_PROVISIONED_POOL = "ProvisionedWorkerPool"
RN_REQUIREMENT_TEMPLATE = "ComputeRequirementTemplate"
RN_ROLE = "Role"
RN_SOURCE_TEMPLATE = "ComputeSourceTemplate"
RN_STRING_ATTRIBUTE_DEFINITION = "StringAttributeDefinition"
RN_UPDATE_APPLICATION_REQUEST = "UpdateApplicationRequest"
# The resource types 'yd resource rename' renames: those whose name the
# Platform takes in an update, by ID (checked live). An Image Family's update
# finds the family by its name, and a Keyring's takes only a description.
RENAMEABLE_RESOURCE_TYPES = (
    RN_SOURCE_TEMPLATE,
    RN_REQUIREMENT_TEMPLATE,
    RN_GROUP,
    RN_APPLICATION,
)

# Entity type names (used as CLI arguments and for dispatch)
ET_ALLOWANCES = "allowances"
ET_APPLICATIONS = "applications"
ET_ATTRIBUTE_DEFINITIONS = "attribute-definitions"
ET_COMPUTE_REQUIREMENT_TEMPLATES = "compute-requirement-templates"
ET_COMPUTE_REQUIREMENTS = "compute-requirements"
ET_COMPUTE_SOURCE_TEMPLATES = "compute-source-templates"
# A Compute Requirement's sources, as provisioned: no search of their own, but
# read from the Compute Requirement
ET_COMPUTE_SOURCES = "compute-sources"
# The types only 'yd resource export' names: not listed, but written out
ET_CONFIGURED_WORKER_POOLS = "configured-worker-pools"
ET_CREDENTIALS = "credentials"
ET_GROUPS = "groups"
ET_IMAGE_FAMILIES = "image-families"
ET_INSTANCES = "instances"
ET_KEYRINGS = "keyrings"
ET_NAMESPACE_POLICIES = "namespace-policies"
ET_NAMESPACES = "namespaces"
ET_NODES = "nodes"
ET_PERMISSIONS = "permissions"
ET_ROLES = "roles"
ET_TASK_GROUPS = "task-groups"
ET_TASKS = "tasks"
ET_USERS = "users"
ET_WORK_REQUIREMENTS = "work-requirements"
ET_WORKER_POOLS = "worker-pools"
ET_WORKERS = "workers"

# yd-cloud-info's types: what the Platform's Cloud Info service lists, which
# are not entities and have no YellowDog IDs
CI_REGIONS = "regions"
CI_SUB_REGIONS = "sub-regions"
CI_INSTANCE_TYPES = "instance-types"
CI_PRICES = "prices"
CLOUD_INFO_TYPES = (CI_REGIONS, CI_SUB_REGIONS, CI_INSTANCE_TYPES, CI_PRICES)
