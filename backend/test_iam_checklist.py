"""PR-A: IAM checklist (no behaviour change).

Lesson from PR #157: code shipped calling dynamodb:BatchGetItem
while ApiFunction IAM did not grant it, so every media page hit
AccessDenied and zero photos loaded. This test statically scans
every boto3 call in backend/*.py (non-test), maps it to the IAM
action it needs, and asserts the action is granted in the correct
function's template.yaml policy (ApiFunction / DerivativeFunction).

Shared modules (store.py, gallery_s3.py, events_service.py) are
imported by both functions, but not every code path runs in both.
Paths that provably run in only one function are listed in
KNOWN_SINGLE_FUNCTION_PATHS with the reason; anything else missing
from a function's policy fails the suite. Future Phase 1 gaps
(SQS queue, sweeper Scan, workflow hygiene) are expectedFailure
tests below: they are explicit, named, and will turn into
unexpected successes (suite failure) when the gap is closed, so
the allowlist cannot silently rot.
"""
import ast
import os
import re
import unittest

BACKEND = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BACKEND)

# boto3 method name -> IAM actions it requires.
METHOD_ACTIONS = {
    # DynamoDB (resource Table + meta.client)
    "get_item": {"dynamodb:GetItem"},
    "put_item": {"dynamodb:PutItem"},
    "update_item": {"dynamodb:UpdateItem"},
    "delete_item": {"dynamodb:DeleteItem"},
    "query": {"dynamodb:Query"},
    "scan": {"dynamodb:Scan"},
    "batch_get_item": {"dynamodb:BatchGetItem"},
    "batch_write_item": {"dynamodb:BatchWriteItem"},
    # S3 (HeadObject is covered by s3:GetObject; presigned URLs are
    # signed locally and need the underlying action at use time;
    # managed multipart transfer is covered by s3:PutObject for
    # create/part/complete, AbortMultipartUpload granted separately)
    "get_object": {"s3:GetObject"},
    "head_object": {"s3:GetObject"},
    "put_object": {"s3:PutObject"},
    "upload_fileobj": {"s3:PutObject", "s3:AbortMultipartUpload"},
    "create_multipart_upload": {"s3:PutObject"},
    "upload_part": {"s3:PutObject"},
    "complete_multipart_upload": {"s3:PutObject"},
    "abort_multipart_upload": {"s3:AbortMultipartUpload"},
    "delete_object": {"s3:DeleteObject"},
    # delete_objects is also called with VersionId entries
    # (gallery_s3 purge paths), so both actions are required.
    "delete_objects": {"s3:DeleteObject", "s3:DeleteObjectVersion"},
    "put_object_tagging": {"s3:PutObjectTagging"},
    "list_objects_v2": {"s3:ListBucket"},
    # Lambda / Rekognition
    "invoke": {"lambda:InvokeFunction"},
    "create_collection": {"rekognition:CreateCollection"},
    "delete_collection": {"rekognition:DeleteCollection"},
    "index_faces": {"rekognition:IndexFaces"},
    "search_faces_by_image": {"rekognition:SearchFacesByImage"},
    "delete_faces": {"rekognition:DeleteFaces"},
    # SQS (Phase 1 PR-C/D; no callers yet, mapped so the checklist
    # catches them the moment they land)
    "send_message": {"sqs:SendMessage"},
    "send_message_batch": {"sqs:SendMessage"},
    "receive_message": {"sqs:ReceiveMessage"},
    "delete_message": {"sqs:DeleteMessage"},
    "get_queue_attributes": {"sqs:GetQueueAttributes"},
}

# Actions a shared-module code path needs that only ONE function
# actually executes. (function, action) -> reason. Everything not
# listed here must be granted to BOTH functions.
KNOWN_SINGLE_FUNCTION_PATHS = {
    ("DerivativeFunction", "lambda:InvokeFunction"):
        "app.py only: ApiFunction invokes DerivativeFunction "
        "(reprocess/repair/ZIP/purge); derivative never invokes.",
    ("DerivativeFunction", "rekognition:SearchFacesByImage"):
        "events_service guest selfie search is ApiFunction-only; "
        "derivative only indexes/deletes faces.",
    ("DerivativeFunction", "dynamodb:BatchGetItem"):
        "store.get_media_many caller is app.py media page fetch "
        "(PR #156/#157); derivative ZIP selection uses Query.",
    ("ApiFunction", "dynamodb:BatchWriteItem"):
        "store.delete_many runs in DerivativeFunction purge/expiry; "
        "ApiFunction queues purge async (inline only in local/dev "
        "when DERIVATIVE_FUNCTION_NAME is unset).",
}


def _template():
    with open(os.path.join(ROOT, "template.yaml")) as fh:
        return fh.read()


def _function_section(template, name, next_name):
    start = template.index("\n  %s:\n" % name)
    end = template.index("\n  %s:\n" % next_name, start)
    return template[start:end]


def _granted_actions(section):
    actions = set(re.findall(r"-\s+([a-z0-9]+:[A-Za-z]+)\s*$",
                             section, re.M))
    actions.update(re.findall(r"Action:\s+([a-z0-9]+:[A-Za-z]+)\s*$",
                              section, re.M))
    return actions


def _sid_block(section, sid):
    start = section.index("Sid: %s" % sid)
    nxt = section.find("Sid: ", start + 1)
    return section[start:nxt if nxt != -1 else len(section)]


def _code_actions():
    """action -> set of 'file:line method' call sites (non-test)."""
    found = {}
    for fname in sorted(os.listdir(BACKEND)):
        if not fname.endswith(".py") or fname.startswith("test_"):
            continue
        with open(os.path.join(BACKEND, fname)) as fh:
            tree = ast.parse(fh.read(), fname)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute):
                continue
            method = func.attr
            actions = METHOD_ACTIONS.get(method)
            if method == "get_paginator" and node.args and \
                    isinstance(node.args[0], ast.Constant):
                paginator = node.args[0].value
                actions = {"list_object_versions":
                           {"s3:ListBucketVersions"},
                           "list_objects_v2": {"s3:ListBucket"},
                           }.get(paginator)
                method = "get_paginator(%s)" % paginator
            if method == "generate_presigned_url" and node.args and \
                    isinstance(node.args[0], ast.Constant):
                actions = METHOD_ACTIONS.get(node.args[0].value)
                method = "generate_presigned_url(%s)" % node.args[0].value
            if not actions:
                continue
            for action in actions:
                found.setdefault(action, set()).add(
                    "%s:%d %s" % (fname, node.lineno, method))
    return found


class IamChecklistTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = _template()
        cls.api = _function_section(cls.template, "ApiFunction",
                                    "DerivativeFunction")
        cls.derivative = _function_section(
            cls.template, "DerivativeFunction", "DerivativeDLQ")
        cls.grants = {"ApiFunction": _granted_actions(cls.api),
                      "DerivativeFunction":
                      _granted_actions(cls.derivative)}
        cls.code = _code_actions()
        with open(os.path.join(
                ROOT, ".github", "workflows",
                "deploy-backend.yml")) as fh:
            cls.workflow = fh.read()

    def test_scan_finds_known_actions(self):
        # Guard against the scanner silently finding nothing.
        for action in ("dynamodb:BatchGetItem",
                       "dynamodb:BatchWriteItem", "s3:GetObject",
                       "s3:PutObject", "lambda:InvokeFunction",
                       "rekognition:IndexFaces",
                       "s3:ListBucketVersions"):
            self.assertIn(action, self.code, action)

    def test_every_code_action_granted_to_executing_function(self):
        missing = []
        for action, sites in sorted(self.code.items()):
            for function in ("ApiFunction", "DerivativeFunction"):
                if action in self.grants[function]:
                    continue
                if (function, action) in KNOWN_SINGLE_FUNCTION_PATHS:
                    continue
                missing.append("%s missing %s (called at %s)" % (
                    function, action, ", ".join(sorted(sites)[:3])))
        self.assertEqual(missing, [],
                         "IAM checklist failures:\n" + "\n".join(missing))

    def test_single_function_allowlist_is_not_stale(self):
        # If a grant is added, remove the allowlist entry; if the
        # call site disappears, the entry is dead weight.
        for (function, action), reason in \
                KNOWN_SINGLE_FUNCTION_PATHS.items():
            self.assertIn(action, self.code, (function, action))
            self.assertNotIn(
                action, self.grants[function],
                "%s now grants %s; drop the allowlist entry (%s)"
                % (function, action, reason))

    def test_critical_grants_are_resource_scoped(self):
        # Action presence alone is not enough (PR #157 lesson):
        # pin the Sid + resource pairing for the load-bearing ones.
        api_media = _sid_block(self.api, "DynamoMediaEventMedia")
        self.assertIn("dynamodb:BatchGetItem", api_media)
        self.assertIn("MediaTable.Arn", api_media)
        self.assertIn("EventMediaTable.Arn", api_media)

        invoke = _sid_block(self.api, "InvokeDerivativeForReprocess")
        self.assertIn("lambda:InvokeFunction", invoke)
        self.assertIn("DerivativeFunction.Arn", invoke)

        deriv_media = _sid_block(self.derivative, "DynamoMedia")
        self.assertIn("dynamodb:BatchWriteItem", deriv_media)
        self.assertIn("MediaTable.Arn", deriv_media)

        # Guest search stays ApiFunction-only.
        self.assertIn("rekognition:SearchFacesByImage",
                      self.grants["ApiFunction"])
        self.assertNotIn("rekognition:SearchFacesByImage",
                         self.grants["DerivativeFunction"])

    def test_s3_prefixes_scoped_both_functions(self):
        for name, section in (("ApiFunction", self.api),
                              ("DerivativeFunction", self.derivative)):
            for prefix in ("originals/*", "previews/*",
                           "snapfind/events/*"):
                self.assertIn(prefix, section, (name, prefix))

    def test_dynamodb_tables_pay_per_request(self):
        modes = re.findall(r"BillingMode:\s+(\S+)", self.template)
        self.assertEqual(len(modes), 6, modes)
        self.assertEqual(set(modes), {"PAY_PER_REQUEST"})

    def test_ops_resources_gated_and_default_off(self):
        # Current truth (Phase 1 PR-C revisits): DLQ/alarms/log
        # group exist only under OpsEnabled, default false, and
        # DerivativeFunction has no DeadLetterQueue property.
        self.assertRegex(self.template,
                         r"EnableOpsResources:\n(?:.*\n)*?\s+"
                         r"Default: \"false\"")
        self.assertIn('OpsEnabled: !Equals [!Ref EnableOpsResources, '
                      '"true"]', self.template)
        dlq = self.template.split("\n  DerivativeDLQ:\n", 1)[1]
        self.assertIn("Condition: OpsEnabled", dlq.split("\n  ", 1)[0]
                      if "\n  " in dlq else dlq[:200])
        self.assertNotIn("DeadLetterQueue:", self.derivative)

    def test_notification_outputs_present(self):
        outputs = "\n" + self.template.split("\nOutputs:\n", 1)[1]
        for name in ("DerivativeFunctionArn", "BucketName",
                     "ApiUrl", "DerivativeFunctionName",
                     "BucketNotificationCommand"):
            self.assertIn("\n  %s:\n" % name, outputs, name)
        # Template's one-time notification command covers BOTH
        # prefixes; the deploy workflow managing only originals/
        # is the PR-B gap pinned below.
        self.assertIn('"Value":"originals/"', outputs)
        self.assertIn('"Value":"snapfind/events/"', outputs)
        # DLQ output is ops-gated today (PR-C makes queue/DLQ
        # unconditional and adds queue outputs).
        self.assertIn("DerivativeDLQArn", outputs)

    def test_workflow_manages_originals_notification(self):
        workflow_path = os.path.join(
            ROOT, ".github", "workflows", "deploy-backend.yml")
        with open(workflow_path) as fh:
            workflow = fh.read()
        self.assertIn('"originals/"', workflow)

    def test_pr_b_workflow_full_tests_and_events_notification(self):
        # PR-B: CI runs all backend tests (H-05) and workflow
        # explicitly manages/preserves the snapfind/events/
        # notification alongside originals/ (H-02).
        self.assertIn('unittest discover', self.workflow)
        self.assertIn('"snapfind/events/"', self.workflow)

    def test_http_api_cors_origin_is_frontend_url_ref_only(self):
        # API Gateway rejects duplicate AllowOrigins. The workflow
        # override and template default resolve FrontendUrl to the
        # same origin, so AllowOrigins must contain only the Ref,
        # never that origin again as a literal.
        match = re.search(
            r"(?m)^        AllowOrigins:\n"
            r"((?:^          - .+\n)+)"
            r"^        AllowMethods:",
            self.template)
        self.assertIsNotNone(match, "HttpApi AllowOrigins not found")
        origins = re.findall(r"^          - (.+)$", match.group(1),
                             re.M)
        self.assertEqual(origins, ["!Ref FrontendUrl"])

        default = re.search(
            r"(?m)^  FrontendUrl:\n(?:^    .*\n)*?"
            r"^    Default: (\S+)$", self.template)
        self.assertIsNotNone(default, "FrontendUrl default not found")
        workflow_value = re.search(
            r'"FrontendUrl=([^"]+)"', self.workflow)
        self.assertIsNotNone(workflow_value,
                             "workflow FrontendUrl override not found")
        self.assertEqual(workflow_value.group(1), default.group(1))
        self.assertNotIn(default.group(1), origins)
        resolved = [default.group(1) if origin == "!Ref FrontendUrl"
                    else origin for origin in origins]
        self.assertEqual(len(resolved), len(set(resolved)), resolved)


class Phase1KnownGapsTest(unittest.TestCase):
    """Explicit expected failures: closing a gap must update this
    file in the same PR (unexpected success fails the suite)."""

    @classmethod
    def setUpClass(cls):
        cls.template = _template()
        cls.api = _function_section(cls.template, "ApiFunction",
                                    "DerivativeFunction")
        cls.derivative = _function_section(
            cls.template, "DerivativeFunction", "DerivativeDLQ")
        with open(os.path.join(
                ROOT, ".github", "workflows",
                "deploy-backend.yml")) as fh:
            cls.workflow = fh.read()

    @unittest.expectedFailure
    def test_pr_c_sqs_queue_grants(self):
        # PR-C: one SQS queue + DLQ, ReportBatchItemFailures,
        # MaximumConcurrency, S3 queue policy SourceArn/SourceAccount,
        # sqs:SendMessage for Api (reprocess/repair enqueue, PR-D)
        # and Derivative (sweeper requeue, PR-D).
        for text in ("DerivativeQueue", "ReportBatchItemFailures",
                     "MaximumConcurrency", "aws:SourceArn",
                     "aws:SourceAccount", "sqs:SendMessage"):
            self.assertIn(text, self.template)

    @unittest.expectedFailure
    def test_pr_d_sweeper_scan_grant(self):
        # PR-D sweeper scans media + event-media for stale
        # processing/uploaded rows; DerivativeFunction has Scan
        # only on galleries/events today.
        for sid in ("DynamoMedia", "DynamoEventMedia"):
            self.assertIn("dynamodb:Scan",
                          _sid_block(self.derivative, sid))


if __name__ == "__main__":
    unittest.main()
