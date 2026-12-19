"""модели данных API"""

from pydantic import BaseModel, ConfigDict


class BaseSchemaModel(BaseModel):
    """общие настройки моделей API"""

    model_config = ConfigDict(
        from_attributes=True,
        validate_assignment=True,
        populate_by_name=True,
    )


class ServiceInfo(BaseSchemaModel):
    """сведения о состоянии сервиса"""

    healthy: bool = True
