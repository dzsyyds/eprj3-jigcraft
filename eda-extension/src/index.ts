/**
 * JigCraft 智治 · 嘉立创EDA专业版伴侣扩展 (.eext)
 *
 * 职责：
 * 1. 从当前打开的 PCB 一键导出标准 JigCraft 快照 JSON（板框/焊盘/过孔/器件），供 `jigcraft extract <snapshot>.json` 消费；
 * 2. 一键导出真实 3D 器件高度 Wavefront OBJ 模型，供 `--obj-3d` 精确提取器件高度；
 * 3. 在 EDA 内生成并展示对应的 CLI / 原生 `.epcb2` 3D 外壳编译命令。
 */
import extensionConfig from '../extension.json' with { type: 'json' };

const EXT_VERSION = String(extensionConfig.version || '0.9.5');
const BRIDGE_REQ_HEADERS = {
	'Content-Type': 'application/json',
	'X-JigCraft-Ext-Version': EXT_VERSION,
};

interface SerializedPad {
	primitiveId: string;
	componentId: string;
	designator: string;
	padNumber: string;
	net: string;
	layer: number;
	x: number;
	y: number;
	rotation: number;
	pad: unknown;
	hole: unknown;
	metallization: boolean;
	padType: number;
}

function sanitizeFileStem(name: string): string {
	const cleaned = name.replace(/[^\w.-]+/g, '_').replace(/^_+|_+$/g, '');
	return cleaned || 'dut_pcb';
}

function serializePad(pad: IPCB_PrimitivePad, designator: string, componentId: string): SerializedPad {
	return {
		primitiveId: pad.getState_PrimitiveId(),
		componentId,
		designator,
		padNumber: pad.getState_PadNumber(),
		net: pad.getState_Net() || '',
		layer: Number(pad.getState_Layer()),
		x: pad.getState_X(),
		y: pad.getState_Y(),
		rotation: pad.getState_Rotation(),
		pad: pad.getState_Pad(),
		hole: pad.getState_Hole(),
		metallization: Boolean(pad.getState_Metallization()),
		padType: Number(pad.getState_PadType()),
	};
}

// eslint-disable-next-line unused-imports/no-unused-vars
export function activate(status?: 'onStartupFinished', arg?: string): void {}

const BRIDGE_BASE_URL = 'http://127.0.0.1:18765';

async function collectPcbSnapshotPayload(): Promise<{ fileStem: string; payload: Record<string, unknown>; counts: { outlines: number; components: number; pads: number; vias: number } } | null> {
	const projInfo = await eda.dmt_Project.getCurrentProjectInfo();
	if (!projInfo) {
		eda.sys_Dialog.showInformationMessage('请先打开一个包含 PCB 文档的工程后再执行操作。', 'JigCraft 智治');
		return null;
	}

	const allPolylines = await eda.pcb_PrimitivePolyline.getAll();
	const outlines: Array<unknown> = [];
	for (const line of allPolylines || []) {
		if (Number(line.getState_Layer()) !== 11)
			continue;
		const poly = line.getState_Polygon();
		if (poly && typeof poly.getSource === 'function')
			outlines.push(poly.getSource());
	}

	const rawComps = await eda.pcb_PrimitiveComponent.getAll();
	const components: Array<Record<string, unknown>> = [];
	const pads: Array<SerializedPad> = [];
	const seenPadIds = new Set<string>();

	for (const comp of rawComps || []) {
		const cid = comp.getState_PrimitiveId();
		const designator = comp.getState_Designator() || '';
		const fpVal = comp.getState_Footprint() as unknown;
		const fpName = typeof fpVal === 'string'
			? fpVal
			: ((fpVal as { name?: string; title?: string; uuid?: string } | null)?.name
				|| (fpVal as { name?: string; title?: string; uuid?: string } | null)?.title
				|| (fpVal as { name?: string; title?: string; uuid?: string } | null)?.uuid
				|| '');

		const model3D = comp.getState_Model3D() as unknown;
		const model3DTitle = (model3D && typeof model3D === 'object' && 'name' in model3D)
			? String((model3D as { name?: string }).name || '')
			: '';
		let otherProperty: Record<string, string> = {};
		try {
			const rawOther = comp.getState_OtherProperty() as Record<string, unknown> | null;
			if (rawOther && typeof rawOther === 'object') {
				const picked: Record<string, string> = {};
				for (const k of [
					'3D Model Title', '3D Model Transform', 'Supplier Footprint', 'Supplier Part',
					'Z-Height of the Board', 'Height', 'Component Height', 'Body Height', 'Package Height',
					'Length of Mating Pin', 'Insulation Height', 'Length of End Connection Pin',
					'Mounting Type', 'Center Height', 'Length',
				]) {
					if (rawOther[k] !== undefined && rawOther[k] !== null && String(rawOther[k]).trim() !== '') {
						picked[k] = String(rawOther[k]);
					}
				}
				otherProperty = picked;
			}
		}
		catch {
			otherProperty = {};
		}

		components.push({
			primitiveId: cid,
			designator,
			name: comp.getState_Name() || '',
			footprint: String(fpName || ''),
			layer: Number(comp.getState_Layer()),
			x: comp.getState_X(),
			y: comp.getState_Y(),
			rotation: comp.getState_Rotation(),
			model3D: Boolean(model3D),
			model3DTitle,
			otherProperty,
			supplierId: comp.getState_SupplierId() || '',
		});

		const pins = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(cid);
		for (const p of pins || []) {
			const sp = serializePad(p, designator, cid);
			if (!seenPadIds.has(sp.primitiveId)) {
				seenPadIds.add(sp.primitiveId);
				pads.push(sp);
			}
		}
	}

	const standalonePads = await eda.pcb_PrimitivePad.getAll();
	for (const p of standalonePads || []) {
		const pid = p.getState_PrimitiveId();
		if (!seenPadIds.has(pid)) {
			seenPadIds.add(pid);
			pads.push(serializePad(p, '', ''));
		}
	}

	const rawVias = await eda.pcb_PrimitiveVia.getAll();
	const vias = (rawVias || []).map(v => ({
		primitiveId: v.getState_PrimitiveId(),
		net: v.getState_Net() || '',
		x: v.getState_X(),
		y: v.getState_Y(),
		diameter: v.getState_Diameter(),
		holeDiameter: v.getState_HoleDiameter(),
		tentedBottom: true,
	}));

	const projectName = projInfo.friendlyName || projInfo.name || 'dut_pcb';
	return {
		fileStem: sanitizeFileStem(projectName),
		payload: {
			schemaVersion: '1.0.0',
			sourceExtension: `${extensionConfig.name}@${extensionConfig.version}`,
			projectName,
			projectUuid: projInfo.uuid,
			outlines,
			components,
			pads,
			vias,
			warnings: [],
		},
		counts: { outlines: outlines.length, components: components.length, pads: pads.length, vias: vias.length },
	};
}

export async function exportPcbSnapshot(): Promise<void> {
	try {
		const collected = await collectPcbSnapshotPayload();
		if (!collected)
			return;
		const { fileStem, payload, counts } = collected;
		const fileName = `${fileStem}_jigcraft_snapshot.json`;
		const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
		await eda.sys_FileSystem.saveFile(blob, fileName);

		eda.sys_Dialog.showInformationMessage(
			`已导出 ${fileName}\n板框图元: ${counts.outlines} | 器件: ${counts.components} | 焊盘: ${counts.pads} | 过孔: ${counts.vias}\n\n下一步在终端运行:\njigcraft extract ${fileName} -o dut_ir.json`,
			'JigCraft 智治 · 快照导出成功',
		);
	}
	catch (err) {
		const msg = err instanceof Error ? err.message : String(err);
		eda.sys_Dialog.showInformationMessage(`导出 PCB 快照失败: ${msg}`, 'JigCraft 智治 · 错误');
	}
}

export async function openWorkbench(): Promise<void> {
	try {
		await eda.sys_IFrame.openIFrame('/iframe/panel.html', 980, 720, 'jigcraft-panel', {
			title: 'JigCraft 智治 v0.9.5 · 机电协同与多板叠层工作台',
			maximizeButton: true,
			minimizeButton: true,
		});
	}
	catch (err) {
		const msg = err instanceof Error ? err.message : String(err);
		eda.sys_Dialog.showInformationMessage(`打开协同面板失败: ${msg}`, 'JigCraft 智治 · 错误');
	}
}

export async function runLocalAudit(): Promise<void> {
	try {
		const collected = await collectPcbSnapshotPayload();
		if (!collected)
			return;
		const resp = await eda.sys_ClientUrl.request(
			`${BRIDGE_BASE_URL}/api/audit`,
			'POST',
			JSON.stringify({ snapshot: collected.payload }),
			{ headers: BRIDGE_REQ_HEADERS },
		);
		const data = JSON.parse(await resp.text()) as {
			ok: boolean;
			code?: string;
			message?: string;
			error?: string;
			project_name?: string;
			error_count?: number;
			warning_count?: number;
			highlight_designators?: string[];
			issues?: Array<{ severity: string; designator?: string; message: string }>;
		};
		if (resp.status === 426 || data.code === 'UPGRADE_REQUIRED') {
			eda.sys_Dialog.showInformationMessage(
				data.message || `扩展版本 (v${EXT_VERSION}) 过旧，请更新或重新导入最新 .eext 扩展包。`,
				'JigCraft 智治 · 需要升级扩展',
			);
			return;
		}
		if (!resp.ok || data.error) {
			eda.sys_Dialog.showInformationMessage(
				`审计服务返回错误 (HTTP ${resp.status}):\n${data.error || '未知错误'}`,
				'JigCraft 智治 · 审计失败',
			);
			return;
		}
		const designators = (data.highlight_designators && data.highlight_designators.length > 0)
			? data.highlight_designators
			: Array.from(new Set((data.issues || []).map(i => i.designator || '').filter(Boolean)));
		if (designators.length > 0) {
			try {
				await eda.pcb_SelectControl.doCrossProbeSelect(designators, [], [], true, true);
				await eda.dmt_EditorControl.zoomToSelectedPrimitives();
			}
			catch {
				// 画布交叉高亮仅作增强，不阻断弹窗报告
			}
		}
		const topIssues = (data.issues || []).slice(0, 5).map(i => `[${i.severity}] ${i.message}`);
		eda.sys_Dialog.showInformationMessage(
			[
				`工程: ${data.project_name || collected.fileStem}`,
				`审计结论: ${data.ok ? 'PASS' : 'FAIL'} (错误=${data.error_count ?? 0}, 警告=${data.warning_count ?? 0})`,
				...(designators.length > 0 ? [`已在画布高亮定位: ${designators.join(', ')}`] : []),
				...(topIssues.length > 0 ? ['', ...topIssues] : ['', '无机械或接口朝向异常。']),
			].join('\n'),
			'JigCraft 智治 · 一键机械审计',
		);
	}
	catch (err) {
		const msg = err instanceof Error ? err.message : String(err);
		eda.sys_Dialog.showInformationMessage(
			`连接本地桥接失败 (${msg})\n请确认：\n1. 已在终端启动 jigcraft serve\n2. 已在「扩展管理器」勾选本扩展的「允许外部交互」`,
			'JigCraft 智治 · 本地桥接未连接',
		);
	}
}

export async function runLocalFormShell(): Promise<void> {
	try {
		const collected = await collectPcbSnapshotPayload();
		if (!collected)
			return;
		const resp = await eda.sys_ClientUrl.request(
			`${BRIDGE_BASE_URL}/api/gen-form`,
			'POST',
			JSON.stringify({ snapshot: collected.payload, style: 'robot', mold: false }),
			{ headers: BRIDGE_REQ_HEADERS },
		);
		const data = JSON.parse(await resp.text()) as {
			ok: boolean;
			code?: string;
			message?: string;
			error?: string;
			project_name?: string;
			output_dir?: string;
			preview_png?: string;
			interference_mm3?: number;
			warnings?: string[];
		};
		if (resp.status === 426 || data.code === 'UPGRADE_REQUIRED') {
			eda.sys_Dialog.showInformationMessage(
				data.message || `扩展版本 (v${EXT_VERSION}) 过旧，请更新或重新导入最新 .eext 扩展包。`,
				'JigCraft 智治 · 需要升级扩展',
			);
			return;
		}
		if (!resp.ok || data.error) {
			eda.sys_Dialog.showInformationMessage(
				`生成外壳失败 (HTTP ${resp.status}):\n${data.error || '未知错误'}`,
				'JigCraft 智治 · 生成失败',
			);
			return;
		}
		eda.sys_Dialog.showInformationMessage(
			[
				`工程: ${data.project_name || collected.fileStem}`,
				`门禁结论: ${data.ok ? 'PASS' : 'FAIL'} | 3D干涉=${Number(data.interference_mm3 ?? 0).toFixed(4)} mm3`,
				`输出目录: ${data.output_dir || ''}`,
				...(data.preview_png ? [`预览图: ${data.preview_png}`] : []),
				...(data.warnings && data.warnings.length > 0 ? ['', ...data.warnings.slice(0, 4)] : []),
			].join('\n'),
			'JigCraft 智治 · 一键生成异形外壳',
		);
	}
	catch (err) {
		const msg = err instanceof Error ? err.message : String(err);
		eda.sys_Dialog.showInformationMessage(
			`连接本地桥接失败 (${msg})\n请确认：\n1. 已在终端启动 jigcraft serve\n2. 已在「扩展管理器」勾选本扩展的「允许外部交互」`,
			'JigCraft 智治 · 本地桥接未连接',
		);
	}
}

export async function export3DObj(): Promise<void> {
	try {
		const projInfo = await eda.dmt_Project.getCurrentProjectInfo();
		const stem = sanitizeFileStem(projInfo?.friendlyName || projInfo?.name || 'dut_pcb');
		const objFile = await eda.pcb_ManufactureData.get3DFile(
			`${stem}_components`,
			'obj',
			['Component Model'],
			'Parts',
			true,
		);
		if (!objFile) {
			eda.sys_Dialog.showInformationMessage('未生成 3D OBJ 文件，请确认当前打开的是 PCB 编辑器视图。', 'JigCraft 智治');
			return;
		}
		const isZip = (objFile.type || '').toLowerCase().includes('zip') || (objFile.name || '').toLowerCase().endsWith('.zip');
		const fileName = `${stem}_components.${isZip ? 'zip' : 'obj'}`;
		await eda.sys_FileSystem.saveFile(objFile, fileName);
		eda.sys_Dialog.showInformationMessage(
			`已导出 ${fileName}${isZip ? ' (嘉立创EDA V4 返回 ZIP 包，解压出 .obj 后传给 --obj-3d)' : ''}\n可搭配快照运行:\njigcraft extract ${stem}_jigcraft_snapshot.json --obj-3d ${stem}_components.obj -o dut_ir.json`,
			'JigCraft 智治 · 3D OBJ 导出成功',
		);
	}
	catch (err) {
		const msg = err instanceof Error ? err.message : String(err);
		eda.sys_Dialog.showInformationMessage(`导出 3D OBJ 失败: ${msg}`, 'JigCraft 智治 · 错误');
	}
}

export async function showCliCommands(): Promise<void> {
	const projInfo = await eda.dmt_Project.getCurrentProjectInfo();
	const stem = sanitizeFileStem(projInfo?.friendlyName || projInfo?.name || 'dut_pcb');
	const snap = `${stem}_jigcraft_snapshot.json`;
	const obj = `${stem}_components.obj`;

	eda.sys_Dialog.showInformationMessage(
		[
			`工程: ${projInfo?.friendlyName || projInfo?.name || '未打开工程'}`,
			'',
			'1) 抽取标准化中间表示 (带真实 3D 器件高度):',
			`   jigcraft extract ${snap} --obj-3d ${obj} -o dut_ir.json`,
			'',
			'2) 一键生成 DFT 针床规划 + 3D 治具/外壳 + SolidWorks 包 + 测试脚本:',
			`   jigcraft run-all --eprj3 ${snap} --out-dir ./out`,
			'',
			'3) 生成嘉立创原生 .epcb2 3D 外壳并真机校验:',
			'   jigcraft gen-shell dut_ir.json --probe-plan out/probe_plan.json -o out/native_shell.epcb2 --validate',
		].join('\n'),
		'JigCraft 智治 · CLI / 原生外壳编译命令',
	);
}

export function about(): void {
	eda.sys_Dialog.showInformationMessage(
		[
			`${extensionConfig.displayName} v${extensionConfig.version}`,
			'赛道: 嘉立创EDA AI驱动硬件开发工具生态热身赛 (#嘉立创EDA AI生态热身赛)',
			'能力栈: .eext 伴侣插件(v0.9.5 真实 3D 器件分色 GLB 与安全包络叠加 + 真实器件层高自动解析/本地记忆库 + 多板平行叠层/错位子板/上下盖分装/通孔焊脚防撞与互联定高 + 异步任务队列/历史恢复 + 机械审计定位 + 单板/拼板 DFT 针床 + 按需渲染 Three.js 3D 视口 + 0-DRC 测试底板 + DXF 同步 + build123d 受限沙箱自愈与两片式翻模) + CLI + 14-Tool MCP Server + 原生 .epcb2',
			`仓库: ${extensionConfig.homepage}`,
		].join('\n'),
		'关于 JigCraft 智治',
	);
}
