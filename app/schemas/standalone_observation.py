"""The parcel and farm details sent with a standalone observation report."""

from typing import Optional

from pydantic import BaseModel


class ManualParcelInfo(BaseModel):
    """A parcel as typed in for a standalone report: address, identifier, area and point."""
    address: str = ""
    identifier: str = ""
    area: float = 0.0
    lat: Optional[float] = None
    lng: Optional[float] = None


class ManualFarmInfo(BaseModel):
    """A farm as typed in for a standalone report."""
    name: str = ""
    municipality: str = ""
    administrator: str = ""
    vatID: str = ""
    contactPerson: str = ""
    description: str = ""
