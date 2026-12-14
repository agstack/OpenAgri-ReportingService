"""The service's settings, read from the environment, and the time limits of its outside calls."""

from pydantic import field_validator
from pydantic_settings import BaseSettings
from password_validator import PasswordValidator
from typing import Optional, Any

from os import path

# How long to wait for GateKeeper (sign-in, token checks, registration) before giving up, in seconds.
GATEKEEPER_TIMEOUT_SECONDS = 30
# How long to wait for Farm Calendar's answer (through GateKeeper) when gathering a report's records, in seconds.
FARM_CALENDAR_TIMEOUT_SECONDS = 60


class Settings(BaseSettings):
    """Every setting of the service; each can be set by an environment variable of the same name."""
    PROJECT_ROOT: str = path.dirname(path.dirname(path.realpath(__file__)))

    REPORTING_GATEKEEPER_USERNAME: Optional[str] = None
    REPORTING_GATEKEEPER_PASSWORD: Optional[str] = None
    REPORTING_BACKEND_CORS_ORIGINS: Any = ["*"]

    REPORTING_POSTGRES_USER: str
    REPORTING_POSTGRES_PASSWORD: str
    REPORTING_POSTGRES_DB: str = "reporting"
    REPORTING_POSTGRES_HOST: str = "reportingdb"
    REPORTING_POSTGRES_PORT: int = 5432
    REPORTING_SERVICE_NAME: str = "reporting"
    REPORTING_SERVICE_PORT: int = 8006
    REPORTING_USING_GATEKEEPER: bool = True
    REPORTING_GATEKEEPER_BASE_URL: str = "http://gatekeeper:8001/"
    REPORTING_FARMCALENDAR_BASE_URL: str = "api/proxy/farmcalendar/api/v1"
    REPORTING_FARMCALENDAR_URLS: dict = {
        "irrigations": "/IrrigationOperations/",
        "fertilization": "/FertilizationOperations/",
        "pesticides": "/CropProtectionOperations/",
        "pest": "/Pesticides/",
        "activity_types": "/FarmCalendarActivityTypes/",
        "observations": "/Observations/",
        "operations": "/CompostOperations/",
        "turning_operations": "/CompostTurningOperations/",
        "activities": "/FarmCalendarActivities/",
        "crops": "/FarmCrops/",
        "parcel": "/FarmParcels/",
        "animals": "/FarmAnimals/",
        "animal_activities": "/AnimalActivities/",
        "animal_lactating_activities": "/AnimalLactatingActivities/",
        "materials": "/AddRawMaterialOperations/",
        "machines": "/AgriculturalMachines/",
        "farm": "/Farm/",
        "fertilizers": "/Fertilizers/",
        "crop_planting": "/CropPlantingActivities/",
        "crop_harvest": "/CropHarvestActivities/",
        "start_cultivation": "/StartCultivationActivities/",
        "end_cultivation": "/EndCultivationActivities/",
    }

    REPORTING_FORECASTING_BASE_URL: str = ""
    REPORTING_FORECASTING_URLS: dict = {
        "pest_risk": "/PestRisk/",
    }

    REPORTING_OSM_TILE_URL: str = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    # OSM tile usage policy requires a descriptive User-Agent identifying the
    # application (https://operations.osmfoundation.org/policies/tiles/).
    REPORTING_OSM_USER_AGENT: str = (
        "OpenAgri-ReportingService/1.0 (+https://github.com/agstack/OpenAgri-ReportingService)"
    )

    PDF_DIRECTORY: str = "user_reports/"

    ENABLE_STRESS_TEST_NOTIFICATIONS: bool = False
    STRESS_TEST_CALLBACK_URL: Optional[str] = None

    SQLALCHEMY_DATABASE_URI: Optional[str] = None

    @field_validator("SQLALCHEMY_DATABASE_URI", mode="before")
    @classmethod
    def assemble_db_connection(cls, v: Optional[str], info) -> Any:
        """The database URL: the one given, else one built from the REPORTING_POSTGRES_* settings."""
        if isinstance(v, str):
            return v
        # Built from the settings above (defaults included), which are validated before this field.
        d = info.data
        return "postgresql+psycopg2://{}:{}@{}:{}/{}".format(
            d.get("REPORTING_POSTGRES_USER"), d.get("REPORTING_POSTGRES_PASSWORD"), d.get("REPORTING_POSTGRES_HOST"),
            d.get("REPORTING_POSTGRES_PORT"), d.get("REPORTING_POSTGRES_DB"),
        )

    PASSWORD_SCHEMA_OBJ: PasswordValidator = PasswordValidator()
    PASSWORD_SCHEMA_OBJ.min(8).max(
        100
    ).has().uppercase().has().lowercase().has().digits().has().no().spaces()
    JWT_ACCESS_TOKEN_EXPIRATION_TIME: int = 240   # minutes
    JWT_SIGNING_KEY: str


settings = Settings()
