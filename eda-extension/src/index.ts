/**
 * JigCraft 智治 · 嘉立创EDA专业版伴侣扩展 (.eext)
 *
 * 职责：
 * 1. 从当前打开的 PCB 一键导出标准 JigCraft 快照 JSON（板框/焊盘/过孔/器件），供 `jigcraft extract <snapshot>.json` 消费；
 * 2. 一键导出真实 3D 器件高度 Wavefront OBJ 模型，供 `--obj-3d` 精确提取器件高度；
 * 3. 在 EDA 内生成并展示对应的 CLI / 原生 `.epcb2` 3D 外壳编译命令。
 */
import extensionConfig from '../extension.json' with { type: 'json' };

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

export async function exportPcbSnapshot(): Promise<void> {
	try {
		const projInfo = await eda.dmt_Project.getCurrentProjectInfo();
		if (!projInfo) {
			eda.sys_Dialog.showInformationMessage('请先打开一个包含 PCB 文档的工程后再导出快照。', 'JigCraft 智治');
			return;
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

			components.push({
				primitiveId: cid,
				designator,
				name: comp.getState_Name() || '',
				footprint: String(fpName || ''),
				layer: Number(comp.getState_Layer()),
				x: comp.getState_X(),
				y: comp.getState_Y(),
				rotation: comp.getState_Rotation(),
				model3D: Boolean(comp.getState_Model3D()),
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
		const payload = {
			schemaVersion: '1.0.0',
			sourceExtension: `${extensionConfig.name}@${extensionConfig.version}`,
			projectName,
			projectUuid: projInfo.uuid,
			outlines,
			components,
			pads,
			vias,
			warnings: [],
		};

		const fileName = `${sanitizeFileStem(projectName)}_jigcraft_snapshot.json`;
		const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
		await eda.sys_FileSystem.saveFile(blob, fileName);

		eda.sys_Dialog.showInformationMessage(
			`已导出 ${fileName}\n板框图元: ${outlines.length} | 器件: ${components.length} | 焊盘: ${pads.length} | 过孔: ${vias.length}\n\n下一步在终端运行:\njigcraft extract ${fileName} -o dut_ir.json`,
			'JigCraft 智治 · 快照导出成功',
		);
	}
	catch (err) {
		const msg = err instanceof Error ? err.message : String(err);
		eda.sys_Dialog.showInformationMessage(`导出 PCB 快照失败: ${msg}`, 'JigCraft 智治 · 错误');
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
		const fileName = `${stem}_components.obj`;
		await eda.sys_FileSystem.saveFile(objFile, fileName);
		eda.sys_Dialog.showInformationMessage(
			`已导出 ${fileName}\n可搭配快照运行:\njigcraft extract ${stem}_jigcraft_snapshot.json --obj-3d ${fileName} -o dut_ir.json`,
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
			'能力栈: .eext 伴侣插件 + 10-Cmd CLI + 7-Tool MCP Server + 原生 .epcb2 3D 外壳',
			`仓库: ${extensionConfig.homepage}`,
		].join('\n'),
		'关于 JigCraft 智治',
	);
}
