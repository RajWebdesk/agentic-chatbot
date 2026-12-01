"""Phase 3, Step B: the mock knowledge base."""

import uuid

import pytest

from app.knowledge.adapter import KnowledgeBase
from app.knowledge.factory import get_knowledge_base
from app.knowledge.mock_kb import KnowledgeDocument, MockKnowledgeBase
from app.models import DEFAULT_PROJECT_ID


@pytest.fixture
def kb():
    return get_knowledge_base(DEFAULT_PROJECT_ID)


def sources(snippets):
    return [s.source_title for s in snippets]


def test_follows_the_contract(kb):
    assert isinstance(kb, KnowledgeBase)


@pytest.mark.parametrize(
    ("question", "expected_first"),
    [
        ("What is your return policy?", "Return and exchange policy"),
        ("how long does delivery take", "Shipping and delivery"),
        ("Do you accept UPI or cash on delivery?", "Payment methods"),
        ("is there a warranty on shoes", "Warranty"),
    ],
)
def test_finds_the_right_document(kb, question, expected_first):
    assert sources(kb.search(question))[0] == expected_first


def test_unrelated_question_finds_nothing(kb):
    assert kb.search("do you sell used cars") == []


def test_limit_caps_the_number_of_snippets(kb):
    assert len(kb.search("return refund shipping", limit=1)) == 1


def test_a_project_without_documents_gets_an_empty_knowledge_base_not_someone_elses():
    other = get_knowledge_base(uuid.uuid4())
    assert other.search("What is your return policy?") == []


def test_two_knowledge_bases_never_mix():
    a = MockKnowledgeBase([KnowledgeDocument("Alpha rules", "Alpha returns take 1 day.")])
    b = MockKnowledgeBase([KnowledgeDocument("Beta rules", "Beta returns take 90 days.")])
    assert sources(a.search("returns")) == ["Alpha rules"]
    assert sources(b.search("returns")) == ["Beta rules"]
