from faker import Faker
from src.models.user import UserCreateRequest
from decimal import Decimal

fake = Faker()

class DataFactory:
    @staticmethod
    def create_user_payload(**overrides) -> UserCreateRequest:
        payload = {
            "username": fake.user_name()[:40],
            "email": fake.unique.email(),
            "password": fake.password(length=16),
            "initial_deposit": Decimal(f"{fake.pyfloat(min_value=10.0, max_value=1000.0, right_digits=2):.2f}")
        }
        payload.update(overrides)
        return UserCreateRequest(**payload)
