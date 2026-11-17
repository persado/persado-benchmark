"""Plug your own model in as a baseline:

    persado-benchmark run history.csv --baseline internal=py:examples/my_model.py:score
"""


def score(texts, context):
    """Return one number per text, higher = predicted to perform better.

    `context` has experiment_id, channel, industry and the variants' fields.
    Replace the body with a call to your model.
    """
    urgency = ("today", "tonight", "midnight", "last chance", "ends")
    return [sum(word in t.lower() for word in urgency) for t in texts]
