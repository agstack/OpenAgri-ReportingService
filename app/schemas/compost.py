"""Farm Calendar's compost operations, their nested records and observations, as the reports read them."""

from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime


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

class Operation(BaseModel):
    """Model for farm operations."""

    type: str = Field(alias="@type")
    id: str = Field(alias="@id")
    activityType: Optional[dict] = {}
    title: str = ""
    details: str = ""
    hasStartDatetime: Optional[datetime] = None
    hasEndDatetime: Optional[datetime] = None
    responsibleAgent: Optional[str] = ""
    usesAgriculturalMachinery: List[dict] = []
    isOperatedOn: Optional[dict] = None
    operatedOn: Optional[dict] = {}
    hasMeasurement: list[dict] = None
    hasNestedOperation: list[dict] = None
    usesIrrigationSystem: Optional[str] = None
    hasAgriParcel: Optional[dict] = None


class AddRawMaterialOperation(Operation):
    """Materials added to a compost pile; the same shape also carries turning and watering."""
    usesAgriculturalMachinery: List = []
    hasCompostMaterial: List[CompostMaterial] = []
    hasAppliedAmount: Optional[QuantityValueIrrigation] = None
