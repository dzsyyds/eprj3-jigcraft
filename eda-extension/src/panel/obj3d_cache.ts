export interface Obj3DCacheEntry {
	obj3DText: string;
	obj3DZipBase64: string;
	bytes: number;
	updatedAt: number;
}

export type Model3DMode
	= | 'real_3d'
		| 'cached_3d'
		| 'fallback_disabled'
		| 'fallback_oversize'
		| 'fallback_empty'
		| 'fallback_error'
		| 'fallback_no_api';

export interface Model3DStatus {
	mode: Model3DMode;
	label: string;
	reason: string;
	bytes?: number;
}

export class Obj3DLruCache {
	private readonly maxEntries: number;
	private readonly map = new Map<string, Obj3DCacheEntry>();

	constructor(maxEntries = 8) {
		this.maxEntries = Math.max(1, maxEntries);
	}

	get size(): number {
		return this.map.size;
	}

	get(key: string): Obj3DCacheEntry | null {
		if (!key)
			return null;
		const hit = this.map.get(key);
		if (!hit)
			return null;
		// Refresh recency (delete + re-insert moves key to tail)
		this.map.delete(key);
		this.map.set(key, hit);
		return hit;
	}

	set(key: string, entry: { obj3DText: string; obj3DZipBase64: string; bytes?: number }): void {
		if (!key || (!entry.obj3DText && !entry.obj3DZipBase64))
			return;
		if (this.map.has(key))
			this.map.delete(key);
		const computedBytes = entry.bytes ?? (entry.obj3DText.length + entry.obj3DZipBase64.length);
		this.map.set(key, {
			obj3DText: entry.obj3DText,
			obj3DZipBase64: entry.obj3DZipBase64,
			bytes: computedBytes,
			updatedAt: Date.now(),
		});
		while (this.map.size > this.maxEntries) {
			const oldestKey = this.map.keys().next().value;
			if (oldestKey === undefined)
				break;
			this.map.delete(oldestKey);
		}
	}

	clear(): void {
		this.map.clear();
	}
}

export function formatBytesCompact(bytes: number): string {
	if (!Number.isFinite(bytes) || bytes <= 0)
		return '0 KB';
	if (bytes >= 1024 * 1024)
		return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
	return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}
