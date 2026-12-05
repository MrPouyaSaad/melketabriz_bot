"""Adapter for an approved server-to-server, single-use phone proof verifier."""
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx


@dataclass(frozen=True)
class PhoneVerificationProvider:
    endpoint: str
    service_token: str = field(repr=False)
    issuer: str

    def __post_init__(self):
        parsed = urlsplit(self.endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or not self.issuer or not self.service_token):
            raise ValueError("Invalid phone verifier configuration")

    @classmethod
    def configured(cls):
        endpoint = os.getenv("ADVISOR24_CENTRAL_PHONE_VERIFY_URL")
        if not endpoint:
            return None
        return cls(endpoint, os.getenv("ADVISOR24_CENTRAL_PHONE_VERIFY_TOKEN", ""),
                   os.getenv("ADVISOR24_CENTRAL_PHONE_VERIFY_ISSUER", ""))

    async def verify(self, conversation_id, proof, client):
        response = await client.post(self.endpoint,
                                     json={"conversation_id": conversation_id, "proof": proof, "consume": True},
                                     headers={"Authorization": "Bearer " + self.service_token})
        if response.status_code in {400, 404, 409, 422}:
            return None
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            return None
        now = time.time()
        phone = payload.get("verified_phone")
        if (payload.get("issuer") != self.issuer or payload.get("conversation_id") != conversation_id
                or payload.get("verified_and_consumed") is not True
                or type(payload.get("verified_at")) is not int
                or not now - 300 <= payload["verified_at"] <= now
                or not isinstance(phone, str) or not re.fullmatch(r"09[0-9]{9}", phone)):
            return None
        return phone

    async def __call__(self, conversation_id, proof):
        async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
            return await self.verify(conversation_id, proof, client)
