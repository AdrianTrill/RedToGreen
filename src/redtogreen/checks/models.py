"""The verdict on a patch."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class Rule(StrEnum):
    INVALID = "the patch is empty or can't be applied"
    TOO_LARGE = "it changes more files than a person can review"
    WORKFLOW_CHANGED = "it changes a workflow file"
    TEST_DELETED = "it deletes a test"
    TEST_SKIPPED = "it skips a test"
    ASSERTION_REMOVED = "it removes an assertion, or makes one that can never fail"
    FAILURE_HIDDEN = "it hides a failure instead of fixing it"
    NOT_FIXED = "the original failure is still there"
    STEP_BROKEN = "a step fails that worked before"
    TESTS_BROKEN = "tests fail that worked before"
    TESTS_MISSING = "tests that ran before no longer run"
    TEST_PROVES_NOTHING = "the new test also passes without the fix"


class Rejection(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule: Rule
    detail: str


class TestEdit(BaseModel):
    """A change to an existing test. Allowed, but a person has to look at it."""

    __test__ = False
    model_config = ConfigDict(frozen=True)

    file: str
    test: str
    before: str
    after: str


class Verdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    tree: str = ""
    patch: str = ""
    rejections: list[Rejection] = []
    test_edits: list[TestEdit] = []
