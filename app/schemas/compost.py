"""Farm Calendar's compost operations, their nested records and observations, as the reports read them."""

from pydantic import BaseModel, Field, field_validator
from typing import List, Optional
from datetime import datetime

from schemas.generic import utc_if_naive


class QuantityValue(BaseModel):
    """An amount with its unit."""
    type: str = Field(alias="@type")
    unit: str = ""
    numericValue: float = 0.0

class QuantityValueIrrigation(BaseModel):
    """An amount of water with its unit."""
    unit: str = ""
    numericValue: float = 0.0

class CompostMaterial(BaseModel):
    """A material added to a compost pile, with its amount."""
    type: str = Field(alias="@type")
    typeName: str = ""
    quantityValue: Optional[QuantityValue] = None


class ActivityType(BaseModel):
    """A Farm Calendar activity type."""
    type: str = Field(alias="@type")
    id: str = Field(alias="@id")
    category: Optional[str] = None


class HasResult(BaseModel):
    """An observation's result: a value with its unit."""
    type: str = Field(alias="@type")
    id: Optional[str] = Field(alias="@id", default=None)
    unit: Optional[str] = None
    hasValue: Optional[str] = None

class CropObservation(BaseModel):
    """Model for observations."""

    type: str = Field(alias="@type")
    id: Optional[str] = Field(alias="@id", default=None)
    activityType: Optional[dict] = None
    title: Optional[str] = ""
    details: Optional[str] = ""
    hasStartDatetime: Optional[datetime] = None
    hasEndDatetime: Optional[datetime] = None
    phenomenonTime: Optional[datetime] = None
    responsibleAgent: Optional[str] = None
    usesAgriculturalMachinery: List[dict] = []
    hasResult: Optional[HasResult] = None
    isMeasuredIn: Optional[str] = None
    observedProperty: Optional[str] = None

    _times = field_validator("hasStartDatetime", "hasEndDatetime", "phenomenonTime")(utc_if_naive)

class Operation(BaseModel):
    """Model for farm operations. Read like the other reports' records: a missing or empty title, details,
    measurement list or nested-operation list is fine."""

    type: str = Field(alias="@type")
    id: str = Field(alias="@id")
    activityType: Optional[dict] = {}
    title: Optional[str] = ""
    details: Optional[str] = ""
    hasStartDatetime: Optional[datetime] = None
    hasEndDatetime: Optional[datetime] = None
    responsibleAgent: Optional[str] = ""
    usesAgriculturalMachinery: List[dict] = []
    isOperatedOn: Optional[dict] = None
    operatedOn: Optional[dict] = {}
    hasMeasurement: Optional[list[dict]] = []
    hasNestedOperation: Optional[list[dict]] = []
    usesIrrigationSystem: Optional[str] = None
    hasAgriParcel: Optional[dict] = None

    _times = field_validator("hasStartDatetime", "hasEndDatetime")(utc_if_naive)


class AddRawMaterialOperation(Operation):
    """Materials added to a compost pile; the same shape also carries turning and watering."""
    usesAgriculturalMachinery: List = []
    hasCompostMaterial: List[CompostMaterial] = []
    hasAppliedAmount: Optional[QuantityValueIrrigation] = None
