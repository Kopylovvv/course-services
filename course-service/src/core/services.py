"""логика служебных операций"""

from src.web.schemas import ServiceInfo


def get_service_info() -> ServiceInfo:
    return ServiceInfo()
