import bcrypt

def hash_pin(pin: str) -> str:
    if not pin.isdigit() or len(pin) != 4:
        raise ValueError("PIN must contain exactly 4 digits")

    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(pin.encode(), salt)

    return hashed.decode()


def check_pin(pin: str, hashed_pin: str) -> bool:
    return bcrypt.checkpw(
        pin.encode(),
        hashed_pin.encode()
    )