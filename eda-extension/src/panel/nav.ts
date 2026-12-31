export type NavGroup = 'enclosure' | 'inspect' | 'tools';

export const TAB_GROUP_MAP: Record<string, NavGroup> = {
	shell: 'enclosure',
	multiboard: 'enclosure',
	audit: 'inspect',
	'ai-mesh': 'tools',
	ai: 'tools',
	dxf: 'tools',
	jig: 'tools',
	panel: 'tools',
};

export const GROUP_DEFAULT_TAB: Record<NavGroup, string> = {
	enclosure: 'shell',
	inspect: 'audit',
	tools: 'ai-mesh',
};

export function resolveTabTarget(
	rawTab: unknown,
	groupLastTab: Record<string, string> | undefined,
	_aiMode?: string | undefined,
): { group: NavGroup; paneName: string; subKey: string; nextAiMode?: 'mesh' | 'codegen' } {
	let target = String(rawTab || 'shell');
	if (target === 'testing')
		target = (groupLastTab && groupLastTab.tools && (groupLastTab.tools === 'jig' || groupLastTab.tools === 'panel')) ? groupLastTab.tools : 'jig';
	if (target === 'enclosure' || target === 'inspect' || target === 'tools')
		target = (groupLastTab && groupLastTab[target]) || GROUP_DEFAULT_TAB[target];
	if (target === 'ai-codegen')
		target = 'ai-mesh';
	if (!TAB_GROUP_MAP[target])
		target = 'shell';

	const group = TAB_GROUP_MAP[target];
	let paneName = target;
	let subKey = target;
	let nextAiMode: 'mesh' | 'codegen' | undefined;
	if (target === 'ai-mesh' || target === 'ai') {
		paneName = 'ai';
		subKey = 'ai-mesh';
		nextAiMode = 'mesh';
	}
	return { group, paneName, subKey, nextAiMode };
}
