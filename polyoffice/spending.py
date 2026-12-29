"""Shared admission boundary: local statements are not provider proofs.

The public SIWC docs describe the provider-managed usage settings UI, not an
endpoint supplying an app cap/credits/capacity proof. No fabricated proof.
"""
import math
import time
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Protocol
from .provider import Availability


@dataclass(frozen=True)
class PlanPolicy:
    account: str
    client: str
    expires: int
    credits_disabled: bool
    capacity: Availability


@dataclass(frozen=True)
class PlanIdentity:
    account: str
    client: str
    subject: str = field(repr=False)
    access_digest: str = field(repr=False)

    @classmethod
    def from_record(cls, account, record):
        client, subject, access = (record.get(key) for key in ("client", "subject", "access"))
        if not all(isinstance(value, str) and value for value in (account, client, subject, access)):
            raise PermissionError("plan_identity_unverified")
        return cls(account, client, subject, sha256(access.encode("utf-8")).hexdigest())


@dataclass(frozen=True)
class BoundPlanPolicy:
    identity: PlanIdentity
    route: str
    expires: float
    credits_disabled: bool
    included_capacity: bool


class PolicySource(Protocol):
    def read(self, account: str, client: str) -> PlanPolicy | None: ...

    def read_bound(self, identity: PlanIdentity, route: str) -> BoundPlanPolicy | None: ...


class PublishedPolicy:
    def read(self, account, client):
        return None  # No documented authoritative source implemented.

    def read_bound(self, identity, route):
        return None  # No published verifier for this exact SIWC credential and route.


def require_bound_policy(source, identity, route, credential_expiry, approval_expiry):
    read = getattr(source, "read_bound", None)
    proof = read(identity, route) if callable(read) else None
    if (not isinstance(proof, BoundPlanPolicy) or proof.identity != identity or proof.route != route or
            proof.credits_disabled is not True or proof.included_capacity is not True):
        raise PermissionError("bound_plan_policy_unverified")
    now = time.time()
    for expiry in (proof.expires, credential_expiry, approval_expiry):
        if type(expiry) not in (int, float) or not math.isfinite(expiry) or expiry <= now:
            raise PermissionError("bound_plan_policy_expired")


def require_policy(source, account, client, *, capacity=False):
    proof = source.read(account, client)
    if (not isinstance(proof, PlanPolicy) or proof.account != account or
            proof.client != client or proof.credits_disabled is not True or
            type(proof.expires) not in (int, float) or not math.isfinite(proof.expires) or
            proof.expires <= time.time() or not isinstance(proof.capacity, Availability)):
        raise PermissionError('credit_policy_unverified')
    if capacity and proof.capacity.available is not True:
        raise PermissionError('capacity_unverified')
    return proof
