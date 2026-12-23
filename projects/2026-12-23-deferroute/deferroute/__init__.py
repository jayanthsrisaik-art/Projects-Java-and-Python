"""deferroute: support-ticket routing that auto-routes only when it can bound its error rate."""

QUEUES = ("billing", "technical", "account", "shipping", "returns")
HUMAN = "human_review"

__version__ = "0.1.0"
