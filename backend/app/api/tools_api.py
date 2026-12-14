from fastapi import APIRouter, Depends

from app.api.deps import require_user
from app.core.crypto import generate_keypair, generate_psk

router = APIRouter(prefix="/api/tools", tags=["tools"])


@router.post("/wireguard-keys")
def generate_wireguard_keys(user: str = Depends(require_user)):
    """Generate a fresh WireGuard key pair and preshared key (not stored anywhere)."""
    private_key, public_key = generate_keypair()
    return {
        "private_key": private_key,
        "public_key": public_key,
        "preshared_key": generate_psk(),
    }
