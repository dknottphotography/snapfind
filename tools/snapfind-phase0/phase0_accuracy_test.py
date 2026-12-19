"""SnapFind Events Phase 0 — Rekognition accuracy test (temporary, read-only).

Indexes copies of existing test-gallery photos from S3 into a THROWAWAY
Rekognition collection, searches every indexed face against the collection,
and reports how faces cluster at similarity thresholds 85/90/95.
The collection is always deleted at the end. No photos are copied or
modified; no face images are written to the report.

Env:
  AWS_REGION      default ap-southeast-2
  PHASE0_BUCKET   default dknott-moments-media
  PHASE0_PREFIX   default originals/galleries/anv/
  PHASE0_MAX      max photos to index, default 70
"""

import json
import os
import re
import sys
from collections import Counter, defaultdict

import boto3
from botocore.exceptions import ClientError

REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
BUCKET = os.environ.get("PHASE0_BUCKET", "dknott-moments-media")
PREFIX = os.environ.get("PHASE0_PREFIX", "originals/galleries/anv/")
MAX_PHOTOS = int(os.environ.get("PHASE0_MAX", "70"))
COLLECTION = "snapfind-phase0-test"
THRESHOLDS = [85, 90, 95]
SEARCH_FLOOR = 80  # collect near-misses below the strictest useful threshold


def external_id(key: str, idx: int) -> str:
    base = re.sub(r"[^A-Za-z0-9_.\-:]", "_", key.rsplit("/", 1)[-1])
    return f"{idx:03d}-{base}"[:255]


def cluster(faces, edges, threshold):
    parent = {f["face_id"]: f["face_id"] for f in faces}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, sim in edges:
        if sim >= threshold:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra
    groups = defaultdict(list)
    for f in faces:
        groups[find(f["face_id"])].append(f)
    return sorted(groups.values(), key=len, reverse=True)


def main() -> int:
    s3 = boto3.client("s3", region_name=REGION)
    rek = boto3.client("rekognition", region_name=REGION)
    report = {"bucket": BUCKET, "prefix": PREFIX, "region": REGION}

    # --- probe + list test photos -------------------------------------------
    try:
        keys, token = [], None
        while True:
            kw = {"Bucket": BUCKET, "Prefix": PREFIX}
            if token:
                kw["ContinuationToken"] = token
            page = s3.list_objects_v2(**kw)
            for obj in page.get("Contents", []):
                if obj["Key"].lower().endswith((".jpg", ".jpeg", ".png")):
                    keys.append(obj["Key"])
            if not page.get("IsTruncated"):
                break
            token = page["NextContinuationToken"]
    except ClientError as e:
        report["blocked"] = f"S3 list failed: {e.response['Error']['Code']} {e.response['Error']['Message']}"
        write_report(report)
        print(report["blocked"])
        return 2
    keys = sorted(keys)[:MAX_PHOTOS]
    report["photos_found"] = len(keys)
    print(f"photos to index: {len(keys)}")

    # --- create throwaway collection ----------------------------------------
    try:
        rek.create_collection(CollectionId=COLLECTION)
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if code != "ResourceAlreadyExistsException":
            report["blocked"] = f"Rekognition CreateCollection failed: {code} {e.response['Error']['Message']}"
            write_report(report)
            print(report["blocked"])
            return 2

    faces, unindexed_reasons, index_errors = [], Counter(), []
    try:
        for i, key in enumerate(keys):
            try:
                resp = rek.index_faces(
                    CollectionId=COLLECTION,
                    Image={"S3Object": {"Bucket": BUCKET, "Name": key}},
                    ExternalImageId=external_id(key, i),
                    QualityFilter="AUTO",
                    MaxFaces=50,
                )
            except ClientError as e:
                index_errors.append({"key": key, "error": e.response["Error"]["Code"]})
                continue
            for rec in resp.get("FaceRecords", []):
                face = rec["Face"]
                faces.append({
                    "face_id": face["FaceId"],
                    "photo": key.rsplit("/", 1)[-1],
                    "confidence": round(face.get("Confidence", 0), 1),
                    "bbox": {k: round(v, 3) for k, v in face["BoundingBox"].items()},
                })
            for un in resp.get("UnindexedFaces", []):
                for reason in un.get("Reasons", []):
                    unindexed_reasons[reason] += 1
        report["faces_indexed"] = len(faces)
        report["unindexed_reasons"] = dict(unindexed_reasons)
        report["index_errors"] = index_errors
        print(f"faces indexed: {len(faces)}, unindexed reasons: {dict(unindexed_reasons)}")

        # --- search every face against the collection -----------------------
        by_id = {f["face_id"]: f for f in faces}
        edges, seen = [], set()
        for f in faces:
            resp = rek.search_faces(
                CollectionId=COLLECTION,
                FaceId=f["face_id"],
                FaceMatchThreshold=SEARCH_FLOOR,
                MaxFaces=100,
            )
            for m in resp.get("FaceMatches", []):
                other = m["Face"]["FaceId"]
                if other == f["face_id"] or other not in by_id:
                    continue
                pair = tuple(sorted((f["face_id"], other)))
                if pair in seen:
                    continue
                seen.add(pair)
                edges.append((pair[0], pair[1], round(m["Similarity"], 2)))
        report["edges_at_or_above_80"] = len(edges)

        # --- cluster at each threshold --------------------------------------
        report["thresholds"] = {}
        for t in THRESHOLDS:
            groups = cluster(faces, edges, t)
            multi = [g for g in groups if len(g) > 1]
            report["thresholds"][str(t)] = {
                "people_clusters": len(groups),
                "multi_photo_people": len(multi),
                "singletons": len(groups) - len(multi),
                "largest_cluster_faces": max((len(g) for g in groups), default=0),
                "clusters": [
                    {
                        "faces": len(g),
                        "photos": sorted({x["photo"] for x in g}),
                    }
                    for g in multi
                ],
            }
            print(f"threshold {t}: {len(groups)} people, "
                  f"{len(multi)} in multiple photos, "
                  f"largest cluster {report['thresholds'][str(t)]['largest_cluster_faces']} faces")

        # near-misses: pairs scoring 80-90 (would be hidden at threshold 90)
        near = [
            {"a_photo": by_id[a]["photo"], "b_photo": by_id[b]["photo"], "similarity": sim}
            for a, b, sim in sorted(edges, key=lambda e: -e[2]) if sim < 90
        ]
        report["near_misses_80_to_90"] = near[:50]
        sims = sorted((s for _, _, s in edges), reverse=True)
        report["similarity_distribution"] = {
            "pairs": len(sims),
            "min": sims[-1] if sims else None,
            "median": sims[len(sims) // 2] if sims else None,
            "max": sims[0] if sims else None,
        }
    finally:
        try:
            rek.delete_collection(CollectionId=COLLECTION)
            report["collection_deleted"] = True
            print("throwaway collection deleted")
        except ClientError as e:
            report["collection_deleted"] = False
            report["delete_error"] = e.response["Error"]["Code"]
            print(f"WARNING: collection delete failed: {report['delete_error']}")

    write_report(report)
    return 0


def write_report(report):
    with open("phase0-report.json", "w") as fh:
        json.dump(report, fh, indent=2)
    lines = ["# SnapFind Phase 0 — Rekognition accuracy test", ""]
    if "blocked" in report:
        lines += ["**BLOCKED**", "", report["blocked"]]
    else:
        lines += [
            f"- Photos indexed: {report.get('photos_found')}",
            f"- Faces indexed: {report.get('faces_indexed')}",
            f"- Unindexed face reasons: {report.get('unindexed_reasons')}",
            f"- Index errors: {len(report.get('index_errors', []))}",
            f"- Face pairs scoring >= 80: {report.get('edges_at_or_above_80')}",
            f"- Similarity distribution: {report.get('similarity_distribution')}",
            f"- Collection deleted after test: {report.get('collection_deleted')}",
            "",
        ]
        for t, data in report.get("thresholds", {}).items():
            lines += [
                f"## Threshold {t}",
                f"- People clusters: {data['people_clusters']} "
                f"({data['multi_photo_people']} in multiple photos, "
                f"{data['singletons']} singletons, largest {data['largest_cluster_faces']} faces)",
            ]
            for i, c in enumerate(data["clusters"], 1):
                lines.append(f"  - Person {i}: {c['faces']} faces across {len(c['photos'])} photos: {', '.join(c['photos'])}")
            lines.append("")
        lines.append(f"Near-miss pairs (80-90, hidden at threshold 90): {len(report.get('near_misses_80_to_90', []))} shown in JSON report.")
    text = "\n".join(lines) + "\n"
    with open("phase0-report.md", "w") as fh:
        fh.write(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(text)


if __name__ == "__main__":
    sys.exit(main())
