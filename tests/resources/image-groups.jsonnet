// Machine Image Groups from specifications of their own, each naming its
// family by 'imageFamilyName' beside its namespace, the keys its SDK model
// lacks. The family is this file's own, declared without 'imageGroups', so
// it leaves the groups to their own specifications and the file stands
// alone, as the live layer creates and removes it.
//
// The minimal variant carries only a group's own required properties and no
// 'images', so it leaves any Images alone. The maximal variant sets every
// other settable property, its Images among them: its Image's metadata
// carries the group's metadataSpecification, which the Platform requires of
// every Image in the group (see image-families.jsonnet).

local base = import 'lib/base.libsonnet';

local family = {
  resource: 'MachineImageFamily',
  namespace: base.namespace,
  name: base.name('image-family-of-groups'),
  osType: 'LINUX',
};

local parent = {
  resource: 'MachineImageGroup',
  namespace: base.namespace,
  imageFamilyName: family.name,
};

local groupMin = parent {
  name: 'group-split-min',
  osType: 'LINUX',
};

local groupMax = parent {
  name: 'group-split-max',
  osType: 'LINUX',
  metadataSpecification: { level: 'split-group' },
  images: [
    {
      name: 'image-in-split-group',
      provider: 'AWS',
      providerImageId: '{{aws_image_id}}',
      osType: 'LINUX',
      regions: ['{{aws_region}}'],
      supportedInstanceTypes: ['{{aws_instance_type}}'],
      metadata: { level: 'split-group' },
    },
  ],
};

[family, groupMin, groupMax]
