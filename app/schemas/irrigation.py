"""Farm Calendar's irrigation, fertilisation and crop protection operations, as the reports read them."""

from datetime import datetime
from typing import List, Optional, Union

from pydantic import BaseModel, Field, field_validator

from schemas.generic import utc_if_naive


class QuantityValue(BaseModel):
    """Model for quantity measurements."""

    unit: str
    numericValue: float

class GenericModel(BaseModel):
    """What every operation has: its type, id, title, times, the person responsible and the applied amount."""
    type: str = Field(alias="@type")
    id: str = Field(alias="@id")
    activityType: Optional[dict] = None
    title: Optional[str] = ""
    details: Optional[str] = ""
    hasStartDatetime: Optional[datetime] = None
    hasEndDatetime: Optional[datetime] = None
    responsibleAgent: Optional[str] = None
    usesAgriculturalMachinery: List[dict] = []
    hasAppliedAmount: QuantityValue

    _times = field_validator("hasStartDatetime", "hasEndDatetime")(utc_if_naive)

class IrrigationOperation(GenericModel):
    """Model for irrigation operations."""
    usesIrrigationSystem: Optional[Union[str, dict]] = None
    operatedOn: Optional[dict] = None

class FertilizationOperation(IrrigationOperation):
    """A fertiliser application: the fertiliser, the method and the amount."""
    hasApplicationMethod: Optional[str] = None
    usesFertilizer: Optional[dict] = None

class CropProtectionOperation(GenericModel):
    """A crop protection treatment: the product and the dose."""
    operatedOn: Optional[dict] = None
    usesPesticide: Optional[dict] = None
