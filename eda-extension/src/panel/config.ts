import extensionConfig from '../../extension.json';

export const EXT_VERSION: string = String((extensionConfig as { version?: string }).version || '0.9.5');
export const DEFAULT_BRIDGE_BASE = 'http://127.0.0.1:18765';
export const BRIDGE_STORAGE_KEY = 'jigcraft_bridge_base_v1';
export const PREFS_KEY = 'jigcraft_prefs_v1';
export const VIEWER_CACHE_LIMIT = 24;

export function normalizeBridgeBase(raw: string): string | null {
	const cleaned = String(raw || '').trim().replace(/\/+$/, '');
	if (!cleaned)
		return null;
	const m = /^http:\/\/(127\.0\.0\.1|localhost):(\d{2,5})$/i.exec(cleaned);
	if (!m)
		return null;
	const host = m[1].toLowerCase();
	const port = Number(m[2]);
	if (!Number.isInteger(port) || port < 1024 || port > 65535)
		return null;
	return `http://${host}:${port}`;
}

export function getBridgeBase(): string {
	try {
		const saved = localStorage.getItem(BRIDGE_STORAGE_KEY);
		const valid = saved ? normalizeBridgeBase(saved) : null;
		if (valid)
			return valid;
	}
	catch {}
	return DEFAULT_BRIDGE_BASE;
}

export function setBridgeBase(raw: string): { ok: boolean; value: string; error?: string } {
	const valid = normalizeBridgeBase(raw);
	if (!valid) {
		return {
			ok: false,
			value: getBridgeBase(),
			error: '仅支持 http://127.0.0.1:<端口> 或 http://localhost:<端口>（端口 1024–65535）',
		};
	}
	try {
		localStorage.setItem(BRIDGE_STORAGE_KEY, valid);
	}
	catch {}
	return { ok: true, value: valid };
}

export function resetBridgeBase(): string {
	try {
		localStorage.removeItem(BRIDGE_STORAGE_KEY);
	}
	catch {}
	return DEFAULT_BRIDGE_BASE;
}

export function parseSemver(v: unknown): [number, number, number] | null {
	const m = String(v || '').match(/(\d+)\.(\d+)\.(\d+)/);
	return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

export function isVersionOlder(cur: unknown, minVer: unknown): boolean {
	const a = parseSemver(cur);
	const b = parseSemver(minVer);
	if (!a || !b)
		return false;
	for (let i = 0; i < 3; i++) {
		if (a[i] !== b[i])
			return a[i] < b[i];
	}
	return false;
}
