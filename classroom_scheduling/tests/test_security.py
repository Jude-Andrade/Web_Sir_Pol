from app.core.security import hash_password, verify_password


def test_judelang_salted_password_hashing():
    raw = "MySecurePass2026"
    hashed = hash_password(raw)
    assert hashed != raw
    assert verify_password(raw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False