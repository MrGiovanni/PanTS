#!/usr/bin/env python3
"""Make PanTS label headers consistent with their CT.

In some PanTS cases the label NIfTI header (affine) does not match the CT header,
although the voxel arrays themselves are aligned. Tools that reorient each file by
its own header (e.g. nnU-Net's NibabelIOWithReorient) then flip the label relative
to the CT.

This script finds label files whose affine differs from the CT and writes corrected
copies. Voxel values are never changed and the original files are never modified.

    # 1) report only
    python fix_label_headers.py --root data --dry_run
    # 2) write corrected copies (same folder layout) to data_fixed/
    python fix_label_headers.py --root data --out data_fixed

Then use the files in data_fixed/ in place of the originals with the same name.

Two CT headers are wrong themselves (checked against anatomy). They are listed in
CT_ORIENTATION and get a corrected CT copy as well.

Requires: numpy, nibabel
"""
import argparse
import csv
import os
from multiprocessing import Pool
from pathlib import Path

import nibabel as nib
import numpy as np
from nibabel.orientations import aff2axcodes

# True orientation of the stored voxel array where the CT header is wrong.
CT_ORIENTATION = {"PanTS_00000209": "LAS", "PanTS_00008122": "LPS"}
OPPOSITE = dict(zip("RLAPSI", "LRPAIS"))
SPLITS = (("ImageTr", "LabelTr"), ("ImageTe", "LabelTe"))


def reference_affine(case, ct):
    """CT affine, corrected for the cases in CT_ORIENTATION (field of view is kept)."""
    affine = ct.affine.copy()
    target = CT_ORIENTATION.get(case)
    if target is None:
        return affine
    for axis, (now, want) in enumerate(zip(aff2axcodes(affine), target)):
        if now != want:
            if OPPOSITE[now] != want:
                raise ValueError(f"{case}: cannot map {now} to {want} by a flip")
            affine[:3, 3] += affine[:3, axis] * (ct.shape[axis] - 1)
            affine[:3, axis] *= -1
    return affine


def save_with_affine(img, affine, path):
    out = img.__class__(np.asanyarray(img.dataobj), affine, img.header)
    out.set_data_dtype(img.get_data_dtype())
    out.set_sform(affine, code=1)
    out.set_qform(affine, code=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    nib.save(out, str(path))


def process(job):
    root, out, image_dir, label_dir, case, tol = job
    rows = []
    ct_path = root / image_dir / case / "ct.nii.gz"
    ct = nib.load(str(ct_path))
    ref = reference_affine(case, ct)
    ct_axes, ref_axes = "".join(aff2axcodes(ct.affine)), "".join(aff2axcodes(ref))
    if not np.allclose(ct.affine, ref, atol=tol):
        rows.append([case, image_dir, ct_path.name, ct_axes, ref_axes, "ct_header"])
        if out:
            save_with_affine(ct, ref, out / image_dir / case / ct_path.name)

    case_dir = root / label_dir / case
    for path in sorted(case_dir.rglob("*.nii.gz")):
        label = nib.load(str(path))
        if label.shape != ct.shape:
            rows.append([case, label_dir, path.name, "", ref_axes, "SHAPE_MISMATCH_skipped"])
            continue
        if np.allclose(label.affine, ref, atol=tol):
            continue
        axes = "".join(aff2axcodes(label.affine))
        rows.append([case, label_dir, path.name, axes, ref_axes, "orientation" if axes != ref_axes else "origin_only"])
        if out:
            save_with_affine(label, ref, out / label_dir / path.relative_to(root / label_dir))
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", type=Path, required=True, help="folder with ImageTr, LabelTr, ImageTe, LabelTe")
    p.add_argument("--out", type=Path, help="folder for the corrected copies")
    p.add_argument("--dry_run", action="store_true", help="only report, write no images")
    p.add_argument("--report", type=Path, default=Path("header_report.csv"))
    p.add_argument("--cases", nargs="*", help="limit to these case IDs")
    p.add_argument("--tol", type=float, default=1e-3)
    p.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    a = p.parse_args()
    if not a.dry_run:
        if a.out is None:
            p.error("--out is required unless --dry_run is set")
        if a.out.resolve() == a.root.resolve():
            p.error("--out must differ from --root")
    out = None if a.dry_run else a.out

    jobs = [(a.root, out, i, l, d.name, a.tol)
            for i, l in SPLITS if (a.root / i).is_dir()
            for d in sorted((a.root / i).iterdir())
            if (not a.cases or d.name in a.cases) and (d / "ct.nii.gz").is_file() and (a.root / l / d.name).is_dir()]
    with Pool(a.workers) as pool:
        rows = [r for rs in pool.imap(process, jobs, chunksize=4) for r in rs]

    with open(a.report, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["case", "folder", "file", "header_orientation", "correct_orientation", "type"])
        w.writerows(rows)
    kinds = ("orientation", "origin_only", "ct_header", "SHAPE_MISMATCH_skipped")
    print(f"checked {len(jobs)} cases")
    for k in kinds:
        print(f"  {k}: {sum(r[5] == k for r in rows)} files in {len({r[0] for r in rows if r[5] == k})} cases")
    print(f"report: {a.report}" + ("" if out is None else f", corrected copies: {out}"))


if __name__ == "__main__":
    main()
