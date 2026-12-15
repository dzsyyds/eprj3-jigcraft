"""Generate TC-03 modified_layout.dxf from TC-02 solidworks/jig_layout_1to1.dxf."""

from pathlib import Path
import ezdxf

src_dxf = Path("examples/tc02_esp32_sensor_node/out/cad_out/solidworks/jig_layout_1to1.dxf")
dst_dxf = Path("examples/tc03_ecad_mcad_roundtrip/modified_layout.dxf")
dst_dxf.parent.mkdir(parents=True, exist_ok=True)

doc = ezdxf.readfile(str(src_dxf))
msp = doc.modelspace()

# 1. Shrink right edge of BOARD_OUTLINE from X=50.0 -> X=46.0 (-4.0 mm) to trigger edge-clearance catch on TP10 (X=45.8)
for ent in msp:
    if ent.dxftype() == "LWPOLYLINE" and str(ent.dxf.layer).upper() == "BOARD_OUTLINE":
        pts = list(ent.get_points("xy"))
        new_pts = [(46.0 if abs(x - 50.0) < 1e-4 else x, y) for x, y in pts]
        ent.set_points(new_pts, format="xy")

    # 2. Move mounting hole (3.5, 36.5) -> (5.0, 36.5) (+1.5 mm in X)
    if ent.dxftype() == "CIRCLE" and str(ent.dxf.layer).upper() == "MOUNTING_HOLES":
        cx, cy = float(ent.dxf.center.x), float(ent.dxf.center.y)
        if abs(cx - 3.5) < 1e-3 and abs(cy - 36.5) < 1e-3:
            ent.dxf.center = (5.0, 36.5, 0.0)

doc.saveas(str(dst_dxf))
print(f"Generated {dst_dxf}")
