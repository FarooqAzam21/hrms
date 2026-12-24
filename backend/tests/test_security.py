from app.core.security import hash_password, verify_password, hash_token

def test_password_hashing_and_verification():
    hashed = hash_password("correct horse battery staple")
    assert hashed != "correct horse battery staple"
    assert verify_password("correct horse battery staple", hashed)
    assert not verify_password("wrong password", hashed)

def test_refresh_token_hash_is_one_way_digest():
    token = "opaque-refresh-token"
    assert hash_token(token) != token
    assert hash_token(token) == hash_token(token)
