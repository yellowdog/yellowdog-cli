// Machine Images from specifications of their own, each naming its group and
// that group's family by 'imageGroupName' and 'imageFamilyName' beside its
// namespace, the keys its SDK model lacks. The family and the group are this
// file's own, each declared without its member list ('imageGroups',
// 'images'), so they leave the Images to their own specifications and the
// file stands alone, as the live layer creates and removes it.
//
// The minimal variant carries only an Image's own required properties; the
// maximal one sets every other settable property. Neither the group nor the
// family has a metadataSpecification, so the maximal Image's metadata is its
// own.

local base = import 'lib/base.libsonnet';

local family = {
  resource: 'MachineImageFamily',
  namespace: base.namespace,
  name: base.name('image-family-of-images'),
  osType: 'LINUX',
};

local group = {
  resource: 'MachineImageGroup',
  namespace: base.namespace,
  imageFamilyName: family.name,
  name: 'group-of-images',
  osType: 'LINUX',
};

local parents = {
  resource: 'MachineImage',
  namespace: base.namespace,
  imageFamilyName: family.name,
  imageGroupName: group.name,
};

local imageMin = parents {
  name: 'image-split-min',
  provider: 'AWS',
  providerImageId: '{{aws_image_id}}',
  osType: 'LINUX',
};

local imageMax = parents {
  name: 'image-split-max',
  provider: 'AWS',
  providerImageId: '{{aws_image_id}}',
  osType: 'LINUX',
  regions: ['{{aws_region}}'],
  supportedInstanceTypes: ['{{aws_instance_type}}'],
  metadata: { purpose: 'yd-cli-tests' },
};

[family, group, imageMin, imageMax]
