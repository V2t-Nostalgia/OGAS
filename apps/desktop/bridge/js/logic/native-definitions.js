const TABLE_LABELS = {
  CTechnology: 'technology',
  CBuilding: 'building',
  CBuildingType: 'building',
  CDistrictType: 'district',
  CZoneType: 'zone',
  CStarbaseModuleType: 'starbase_module',
  CStarbaseBuildingType: 'starbase_building',
  CEdict: 'edict',
  CPolicyGroup: 'policy',
  CAscensionPerk: 'ascension_perk',
  CStrategicResource: 'resource',
  CResource: 'resource',
  CShipSize: 'ship_size',
  CTradition: 'tradition',
  CWarGoalType: 'war_goal',
  CResolutionType: 'resolution',
  CSituationApproach: 'situation',
  CGovernmentAuthorityType: 'authority',
  CJobType: 'job',
  CGovernmentCouncilorType: 'council',
  CGfxCulture: 'culture',
  CCosmicStormType: 'storm',
  COverclockType: 'overclock',
  CEspionageOperationType: 'espionage',
  CCouncilAgendaType: 'agenda',
};

export function definitionUnavailable(...reasons) {
  for (const reason of reasons) {
    if (typeof reason !== 'string') continue;
    const table = /^definition_table_unqualified:([\w]+)$/.exec(reason)?.[1];
    if (table) return { table, reason };
  }
  return null;
}

export function definitionUnavailableText(t, table) {
  const label = Object.hasOwn(TABLE_LABELS, table) ? TABLE_LABELS[table] : 'other';
  return t('native.definitions.unavailable', { table: t(`native.definitions.table.${label}`) });
}

export function definitionSelfcheck(status) {
  const check = status?.session?.definition_selfcheck;
  return check?.state === 'pending' || check?.state === 'complete' ? check : null;
}
