"""Default SeenState / ClaimLock adapters (GCS)."""

from .gcs_state import GcsClaimLock, GcsSeenState

__all__ = ["GcsClaimLock", "GcsSeenState"]
