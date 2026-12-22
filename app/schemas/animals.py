"""Farm Calendar's farm animals and their activities and milk recordings, as the animal report reads them."""

from datetime import datetime
from typing import List, Optional, Union
from pydantic import BaseModel, Field, field_validator

from schemas.generic import utc_if_naive


class AnimalGroup(BaseModel):
    """The group an animal belongs to."""
    hasName: Optional[str] = None


class HasAgriParcel(BaseModel):
    """A reference to the parcel an animal is on."""
    id: str = Field(alias="@id")


class Animal(BaseModel):
    """A farm animal."""
    id: str = Field(alias="@id")
    nationalID: Optional[str] = None
    name: Optional[str] = ""
    description: Optional[str] = ""
    hasAgriParcel: Optional[HasAgriParcel] = None
    sex: int
    isCastrated: bool = False
    species: str
    breed: Optional[str] = None
    birthdate: datetime
    isMemberOfAnimalGroup: Optional[AnimalGroup] = None
    status: int
    invalidatedAtTime: Optional[datetime] = None
    dateCreated: Optional[datetime] = None
    dateModified: Optional[datetime] = None


    _times = field_validator("birthdate", "invalidatedAtTime", "dateCreated", "dateModified")(utc_if_naive)

class MilkValue(BaseModel):
    """A milk recording value. Farm Calendar sends these as numbers (e.g. 30.1), observations' results as text."""

    type: Optional[str] = Field(alias="@type", default=None)
    id: Optional[str] = Field(alias="@id", default=None)
    unit: Optional[str] = None
    hasValue: Optional[Union[float, str]] = None


class AnimalActivity(BaseModel):
    """Model for FarmCalendar AnimalActivity / AnimalLactatingActivity records.

    Lactating-specific fields are only populated when the record comes from the AnimalLactatingActivities endpoint.
    """

    type: str = Field(alias="@type", default="AnimalActivity")
    id: Optional[str] = Field(alias="@id", default=None)
    is_lactating: bool = False
    activityType: Optional[dict] = None
    title: Optional[str] = ""
    details: Optional[str] = ""
    hasStartDatetime: Optional[datetime] = None
    hasEndDatetime: Optional[datetime] = None
    responsibleAgent: Optional[str] = None
    hasAnimal: Optional[dict] = None
    hasAgriParcel: Optional[dict] = None
    usesAgriculturalMachinery: List[dict] = []
    isPartOfActivity: Optional[dict] = None

    hasDaysInMilk: Optional[str] = None
    hasLactationNumber: Optional[str] = None
    hasControl: Optional[str] = None
    hasTotalMilkYield: Optional[MilkValue] = None
    hasMilkYield: Optional[MilkValue] = None
    hasRCS: Optional[MilkValue] = None
    hasUrea: Optional[MilkValue] = None
    hasFat: Optional[MilkValue] = None
    hasProtein: Optional[MilkValue] = None
    hasDryMatter: Optional[MilkValue] = None

    _times = field_validator("hasStartDatetime", "hasEndDatetime")(utc_if_naive)
