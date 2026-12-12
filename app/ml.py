"""Lightweight, dependency-free models used by the agents.

Model selection rationale (documented in docs/architecture.md):
* Sentiment   - lexicon + negation/intensifier rules (VADER-style). Transparent,
                deterministic, explainable to business users, no GPU/download.
* Keywords    - stop-word filtered term frequency with bigram support.
* Intent      - Multinomial Naive Bayes with Laplace smoothing, trained on a
                labelled set of routine service enquiries. Fast to retrain in Colab
                and gives calibrated-enough probabilities for the HITL threshold.

All three expose an ``evaluate()`` path so the testing chapter can report accuracy.
"""
from __future__ import annotations

import math
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

TOKEN_RE = re.compile(r"[a-z][a-z']+")

STOPWORDS = set("""
a about above after again against all am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has have
having he her here hers herself him himself his how i if in into is it its itself just me more most
my myself nor now of off on once only or other our ours ourselves out over own same she should
so some such than that the their theirs them themselves then there these they this those through to
too under until up very was we were what when where which while who whom why will with would you your
yours yourself yourselves also get got really one still im ive dont didnt wasnt isnt cant would order
ordered thing things us
""".split())

POSITIVE = {
    "good": 1.5, "great": 2.2, "excellent": 2.8, "amazing": 2.8, "love": 2.6, "loved": 2.6, "fast": 1.4,
    "quick": 1.3, "helpful": 1.8, "friendly": 1.7, "easy": 1.4, "perfect": 2.7, "happy": 2.0,
    "recommend": 1.8, "reliable": 1.6, "smooth": 1.4, "quality": 1.0, "fantastic": 2.7, "pleased": 1.9,
    "resolved": 1.2, "efficient": 1.6, "best": 2.2, "nice": 1.4, "satisfied": 1.8, "well": 0.8,
    "affordable": 1.2, "intuitive": 1.5, "responsive": 1.4, "thanks": 1.2, "thank": 1.2,
}
NEGATIVE = {
    "bad": -1.8, "poor": -1.9, "terrible": -2.8, "awful": -2.7, "slow": -1.5, "late": -1.6, "delayed": -1.6,
    "broken": -2.2, "damaged": -2.2, "refund": -0.8, "rude": -2.3, "unhelpful": -2.0, "confusing": -1.4,
    "expensive": -1.1, "missing": -1.7, "wrong": -1.8, "never": -1.0, "worst": -2.9, "disappointed": -2.1,
    "disappointing": -2.1, "problem": -1.3, "issue": -1.1, "issues": -1.1, "crashed": -2.0, "crash": -2.0,
    "error": -1.5, "cancelled": -1.2, "angry": -2.4, "frustrating": -2.2, "frustrated": -2.2,
    "waiting": -1.0, "overcharged": -2.3, "faulty": -2.2, "lost": -1.6, "unacceptable": -2.6,
}
NEGATIONS = {"not", "no", "never", "isn't", "wasn't", "don't", "didn't", "doesn't", "cannot", "can't", "hardly"}
INTENSIFIERS = {"very": 1.3, "really": 1.25, "extremely": 1.5, "so": 1.2, "super": 1.3, "incredibly": 1.5}


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


# --------------------------------------------------------------------------- sentiment
@dataclass
class SentimentResult:
    score: float
    label: str
    hits: list[str]


def sentiment(text: str) -> SentimentResult:
    toks = tokenize(text)
    total, hits = 0.0, []
    for i, t in enumerate(toks):
        val = POSITIVE.get(t) or NEGATIVE.get(t)
        if val is None:
            continue
        window = toks[max(0, i - 3): i]
        if any(w in NEGATIONS for w in window):
            val *= -0.74
        if i and toks[i - 1] in INTENSIFIERS:
            val *= INTENSIFIERS[toks[i - 1]]
        total += val
        hits.append(t)
    if "!" in text and total:
        total *= 1.1
    score = total / math.sqrt(total * total + 15) if total else 0.0  # VADER-style normalisation
    label = "positive" if score >= 0.15 else "negative" if score <= -0.15 else "neutral"
    return SentimentResult(round(score, 3), label, hits)


# --------------------------------------------------------------------------- keywords
def keywords(text: str, k: int = 5) -> list[str]:
    toks = [t for t in tokenize(text) if t not in STOPWORDS and len(t) > 2]
    counts = Counter(toks)
    for a, b in zip(toks, toks[1:]):
        counts[f"{a} {b}"] += 1.5 if a != b else 0
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    out: list[str] = []
    for term, _ in ranked:
        if any(term in o or o in term for o in out):
            continue
        out.append(term)
        if len(out) == k:
            break
    return out


TOPIC_RULES = {
    "delivery": {"delivery", "shipping", "late", "delayed", "courier", "arrived", "dispatch", "tracking"},
    "product_quality": {"quality", "broken", "damaged", "faulty", "defect", "durable", "material"},
    "pricing": {"price", "expensive", "cheap", "affordable", "overcharged", "discount", "value"},
    "customer_service": {"support", "service", "staff", "agent", "rude", "helpful", "friendly", "response"},
    "app_experience": {"app", "website", "checkout", "crash", "crashed", "login", "error", "intuitive"},
}


def topic(text: str) -> str:
    toks = set(tokenize(text))
    scores = {t: len(toks & words) for t, words in TOPIC_RULES.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else "general"


# --------------------------------------------------------------------------- intent model
INTENT_TRAINING: dict[str, list[str]] = {
    "order_status": [
        "where is my delivery", "my shipment is late where is it", "has the courier collected my order", "order not delivered yet",
        "where is my order", "where is my parcel", "has my order shipped yet", "can you tell me the status of my order",
        "my package has not arrived", "when will my order be delivered", "tracking number for my order",
        "is my parcel on the way", "order still processing when will it ship", "delivery date for my purchase",
        "I have not received my items yet", "what is the eta for my delivery", "check order status please",
    ],
    "refund_request": [
        "refund my order please", "I returned the item when do I get my refund", "want money back", "please process a refund",
        "I want a refund", "please refund my money", "how do I return this item for a refund",
        "the product is broken I want my money back", "request refund for damaged item",
        "can I get a refund for a cancelled order", "charge me twice refund please", "return and refund policy",
        "I was overcharged and need a refund", "money back for faulty product", "refund not received yet",
    ],
    "product_info": [
        "is this available in black", "how big is the monitor", "does it support bluetooth", "tell me more about this product",
        "does this product come in other sizes", "what are the specifications of", "is this item in stock",
        "what colours are available", "does the laptop stand fit a 17 inch", "product dimensions please",
        "is the headset compatible with mac", "what materials is it made from", "do you sell replacement parts",
        "warranty length for this product", "which model is better for office use",
    ],
    "account_billing": [
        "cannot access my account", "update payment card details", "need an invoice", "password reset email not arriving",
        "how do I update my billing address", "I cannot log in to my account", "reset my password",
        "change my payment method", "invoice for my purchase", "VAT receipt needed", "update my email address",
        "close my account", "my card was declined", "download invoice for company", "billing question",
    ],
    "complaint": [
        "I am disgusted with this service", "nobody replies to my emails this is a joke", "I want to speak to a manager", "the support was awful",
        "your service is terrible", "I am very unhappy with the support", "the agent was rude to me",
        "worst experience ever", "I want to make a formal complaint", "this is unacceptable",
        "I have been waiting weeks and nobody answers", "very disappointed with your company",
        "escalate this to a manager", "your courier damaged my parcel and nobody cares",
    ],
}


_NB_STOP = {"i", "my", "the", "a", "an", "to", "for", "of", "is", "it", "me", "you", "your", "can", "please",
            "this", "and", "with", "do", "does", "has", "have", "been", "was", "be", "on", "in", "yet", "what"}


def _stem(t: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if t.endswith(suf) and len(t) - len(suf) >= 3:
            return t[: -len(suf)]
    return t


@dataclass
class NaiveBayesIntent:
    alpha: float = 1.0
    class_counts: Counter = field(default_factory=Counter)
    token_counts: dict = field(default_factory=lambda: defaultdict(Counter))
    vocab: set = field(default_factory=set)

    @staticmethod
    def _features(text: str) -> list[str]:
        toks = [_stem(t) for t in tokenize(text) if len(t) > 1 and t not in _NB_STOP]
        return toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]

    def fit(self, samples: list[tuple[str, str]]) -> "NaiveBayesIntent":
        for text, label in samples:
            self.class_counts[label] += 1
            feats = self._features(text)
            self.token_counts[label].update(feats)
            self.vocab.update(feats)
        return self

    def predict_proba(self, text: str) -> dict[str, float]:
        feats = self._features(text)
        n = sum(self.class_counts.values())
        v = len(self.vocab)
        logp = {}
        for c, cc in self.class_counts.items():
            total = sum(self.token_counts[c].values())
            lp = math.log(cc / n)
            for f in feats:
                lp += math.log((self.token_counts[c][f] + self.alpha) / (total + self.alpha * v))
            logp[c] = lp
        m = max(logp.values())
        exp = {c: math.exp(lp - m) for c, lp in logp.items()}
        z = sum(exp.values())
        return {c: e / z for c, e in sorted(exp.items(), key=lambda kv: -kv[1])}

    def predict(self, text: str) -> tuple[str, float]:
        proba = self.predict_proba(text)
        label = next(iter(proba))
        # Out-of-vocabulary text should not look confident.
        known = sum(1 for f in self._features(text) if f in self.vocab)
        conf = proba[label] if known else 0.0
        return label, round(conf, 3)


def _dataset() -> list[tuple[str, str]]:
    return [(t, label) for label, texts in INTENT_TRAINING.items() for t in texts]


_MODEL: NaiveBayesIntent | None = None


def intent_model() -> NaiveBayesIntent:
    global _MODEL
    if _MODEL is None:
        _MODEL = NaiveBayesIntent().fit(_dataset())
    return _MODEL


def classify_intent(text: str) -> tuple[str, float]:
    return intent_model().predict(text)


def evaluate_intent(seed: int = 7, test_ratio: float = 0.25) -> dict:
    """Stratified hold-out evaluation; reported in the dashboard and docs."""
    rng = random.Random(seed)
    train, test = [], []
    for label, texts in INTENT_TRAINING.items():
        t = texts[:]
        rng.shuffle(t)
        k = max(2, int(len(t) * test_ratio))
        test += [(x, label) for x in t[:k]]
        train += [(x, label) for x in t[k:]]
    model = NaiveBayesIntent().fit(train)
    labels = sorted(INTENT_TRAINING)
    confusion = {a: {b: 0 for b in labels} for a in labels}
    correct = 0
    for text, label in test:
        pred, _ = model.predict(text)
        confusion[label][pred] += 1
        correct += pred == label
    per_class = {}
    for c in labels:
        tp = confusion[c][c]
        fp = sum(confusion[o][c] for o in labels if o != c)
        fn = sum(confusion[c][o] for o in labels if o != c)
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        per_class[c] = {"precision": round(p, 3), "recall": round(r, 3),
                        "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0}
    return {"model": "MultinomialNaiveBayes(alpha=1.0, unigrams+bigrams)",
            "train_size": len(train), "test_size": len(test),
            "accuracy": round(correct / len(test), 3),
            "macro_f1": round(sum(v["f1"] for v in per_class.values()) / len(labels), 3),
            "per_class": per_class, "confusion": confusion}


SENTIMENT_EVAL = [
    ("Fast delivery and great quality, very happy", "positive"),
    ("Excellent support, the agent was friendly and helpful", "positive"),
    ("Love the product, would recommend", "positive"),
    ("Checkout was smooth and easy", "positive"),
    ("The parcel arrived late and the box was damaged", "negative"),
    ("Terrible service, nobody answered my emails", "negative"),
    ("The app crashed twice during checkout, frustrating", "negative"),
    ("Not good at all, very disappointed", "negative"),
    ("Item arrived on Tuesday", "neutral"),
    ("I ordered the blue version", "neutral"),
    ("The product was not bad", "positive"),
    ("Support was not helpful", "negative"),
]


def evaluate_sentiment() -> dict:
    correct = sum(sentiment(t).label == y for t, y in SENTIMENT_EVAL)
    return {"model": "Lexicon sentiment with negation & intensifiers",
            "test_size": len(SENTIMENT_EVAL), "accuracy": round(correct / len(SENTIMENT_EVAL), 3)}
