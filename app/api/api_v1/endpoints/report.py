"""The report endpoints.

Each POST checks the request, answers with the new report's id and makes the PDF in the background; GET
/{report_id}/ returns the PDF, 202 while it is being made, or why it could not be made.
"""

import datetime
import os
import uuid
from typing import Annotated, Optional

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    BackgroundTasks,
)
from pydantic import UUID4

from api import deps
from core import settings
from schemas import PDF, ManualFarmInfo, ManualParcelInfo, QualityCertification
from utils import decode_jwt_token
from utils.animals_report import process_animal_data
from utils.farm_calendar_report import process_farm_calendar_data
from utils.field_notebook_report import process_field_notebook_data
from utils.irrig_fert_pest_report import process_irrigation_fertilization_data
from utils.standalone_observation_report import process_standalone_observation_data
from utils.report_status import read_failure, run_report
from fastapi.responses import FileResponse

router = APIRouter()

# The signed-in account: GateKeeper's token, or the service's own user when it runs without GateKeeper.
Account = Annotated[object, Depends(deps.get_current_user)]


def _check_period(from_date: Optional[datetime.date], to_date: Optional[datetime.date]) -> None:
    """Both dates are included in a report, so they may be the same day but not reversed."""
    if from_date and to_date and from_date > to_date:
        raise HTTPException(
            status_code=422,
            detail=f"from_date ({from_date.isoformat()}) must be on or before to_date ({to_date.isoformat()}).",
        )


def _checked_id(name: str, value: Optional[str]) -> Optional[str]:
    """A Farm Calendar id from the query string as a UUID, or None when it was left out.

    Checked before the report is queued: ids end up in Farm Calendar URLs, and a malformed one could only fail later, in
    the background.
    """
    if value is None or not value.strip():
        return None
    try:
        return str(uuid.UUID(value.strip()))
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail=f"{name} is not a valid Farm Calendar id; it must be a UUID such as "
                   "3fa85f64-5717-4562-b3fc-2c963f66afa6.",
        ) from None


def _new_report(token, data: Optional[UploadFile] = None) -> tuple[str, str]:
    """A new report's id and file name (<owner>/<id>).

    The owner is the GateKeeper user, or the service's own account without GateKeeper; then the records must be
    uploaded, as Farm Calendar can't be reached.
    """
    uuid_v4 = str(uuid.uuid4())
    user_id = (
        decode_jwt_token(token)["user_id"]
        if settings.REPORTING_USING_GATEKEEPER
        else token.id
    )
    if not data and not settings.REPORTING_USING_GATEKEEPER:
        raise HTTPException(
            status_code=400,
            detail="Data file must be provided if gatekeeper is not used.",
        )
    return uuid_v4, f"{user_id}/{uuid_v4}"


async def _uploaded(data: Optional[UploadFile]) -> Optional[bytes]:
    """The uploaded file's content, or None when there is none."""
    return await data.read() if data else None


def _raise_if_failed(pdf_file_name: str) -> None:
    """A report whose background job failed answers with the reason instead of "still being made"."""
    failure = read_failure(pdf_file_name)
    if failure:
        raise HTTPException(status_code=failure["status_code"], detail=failure["detail"])


@router.get("/{report_id}/", response_class=FileResponse)
def retrieve_generated_pdf(
    report_id: str,
    token: Account,
):
    """Retrieve generated PDF file.

    202 while the report is being made; 422 or 500 with the reason ("detail") if it could not be made.
    """
    user_id = (
        decode_jwt_token(token)["user_id"]
        if settings.REPORTING_USING_GATEKEEPER
        else token.id
    )

    file_path = f"{settings.PDF_DIRECTORY}{user_id}/{report_id}.pdf"

    if not os.path.exists(file_path):
        _raise_if_failed(f"{user_id}/{report_id}")
        raise HTTPException(
            status_code=202,
            detail=f"PDF uuid {report_id} is being generated. Please be patient and try again in couple of seconds.",
        )

    return FileResponse(
        path=file_path, media_type="application/pdf", filename=f"{report_id}"
    )


@router.post("/irrigation-report/", response_model=PDF)
async def generate_irrigation_report(
    background_tasks: BackgroundTasks,
    token: Account,
    irrigation_id: str = None,
    data: UploadFile = None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    parcel_id: str = None
):
    """Generates Irrigation Report PDF file."""
    _check_period(from_date, to_date)
    irrigation_id = _checked_id("irrigation_id", irrigation_id)
    parcel_id = _checked_id("parcel_id", parcel_id)
    uuid_v4, uuid_of_pdf = _new_report(token, data)
    data = await _uploaded(data)
    background_tasks.add_task(
        run_report,
        process_irrigation_fertilization_data,
        data=data,
        token=token,
        pdf_file_name=uuid_of_pdf,
        from_date=from_date,
        to_date=to_date,
        operation_id=irrigation_id,
        parcel_id=parcel_id
    )

    return PDF(uuid=uuid_v4)


@router.post("/compost-report/", response_model=PDF)
async def generate_generic_observation_report(
    background_tasks: BackgroundTasks,
    token: Account,
    calendar_activity_type: str = None,
    data: UploadFile = None,
    operation_id: str = None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    parcel_id: str = None
):
    """Generates Observation Report PDF file.

    All Farm Calendar Observation Type values are possible as input

    """
    _check_period(from_date, to_date)
    operation_id = _checked_id("operation_id", operation_id)
    parcel_id = _checked_id("parcel_id", parcel_id)

    uuid_v4, uuid_of_pdf = _new_report(token, data)
    data = await _uploaded(data)
    background_tasks.add_task(
        run_report,
        process_farm_calendar_data,
        calendar_activity_type=calendar_activity_type,
        token=token,
        data=data,
        pdf_file_name=uuid_of_pdf,
        operation_id=operation_id,
        from_date=from_date,
        to_date=to_date,
        parcel_id=parcel_id
    )

    return PDF(uuid=uuid_v4)


@router.post("/animal-report/", response_model=PDF)
async def generate_animal_report(
    background_tasks: BackgroundTasks,
    token: Account,
    farm_animal_id: str = None,
    animal_group: Optional[str] = None,
    name: Optional[str] = None,
    parcel: Optional[UUID4] = None,
    status: Optional[int] = None,
    data: UploadFile = None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    parcel_id: str = None
):
    """Generates Animal Report PDF file.

    The animals are those on the parcel (parcel_id, or parcel) and matching the other filters,
    or the one farm_animal_id, which must then be on that parcel. from_date and to_date (both
    included) limit the animals' activities in the report.
    """
    _check_period(from_date, to_date)
    farm_animal_id = _checked_id("farm_animal_id", farm_animal_id)
    parcel_id = _checked_id("parcel_id", parcel_id)
    uuid_v4, uuid_of_pdf = _new_report(token, data)

    # Farm Calendar list filters; the parcel also applies to one farm_animal_id or an uploaded file.
    params = {}
    if animal_group:
        params["animal_group"] = animal_group
    if name:
        params["name"] = name
    if parcel:
        params["parcel"] = str(parcel)
    if status is not None:
        params["status"] = status
    if parcel_id:
        params["parcel"] = parcel_id
    data = await _uploaded(data)
    background_tasks.add_task(
        run_report,
        process_animal_data,
        data=data,
        token=token,
        params=params,
        pdf_file_name=uuid_of_pdf,
        from_date=from_date,
        to_date=to_date,
        farm_animal_id=farm_animal_id,
    )

    return PDF(uuid=uuid_v4)



@router.post("/fertilization-report/", response_model=PDF)
async def generate_fertilization_report(
    background_tasks: BackgroundTasks,
    token: Account,
    fertilization_id: str = None,
    data: UploadFile = None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    parcel_id: str = None
):
    """Generates Fertilization Report PDF file."""
    _check_period(from_date, to_date)
    fertilization_id = _checked_id("fertilization_id", fertilization_id)
    parcel_id = _checked_id("parcel_id", parcel_id)
    uuid_v4, uuid_of_pdf = _new_report(token, data)
    data = await _uploaded(data)
    background_tasks.add_task(
        run_report,
        process_irrigation_fertilization_data,
        data=data,
        token=token,
        pdf_file_name=uuid_of_pdf,
        from_date=from_date,
        to_date=to_date,
        operation_id=fertilization_id,
        parcel_id=parcel_id,
        kind="fertilisation",
    )

    return PDF(uuid=uuid_v4)


@router.get("/standalone-observation-report/{report_id}/", response_class=FileResponse)
def retrieve_standalone_observation_pdf(report_id: str):
    """Retrieve a standalone-observation PDF.

    No authentication required — matches the no-auth POST endpoint.
    """
    file_path = f"{settings.PDF_DIRECTORY}standalone/{report_id}.pdf"

    if not os.path.exists(file_path):
        _raise_if_failed(f"standalone/{report_id}")
        raise HTTPException(
            status_code=202,
            detail=f"PDF uuid {report_id} is being generated. Please be patient and try again in couple of seconds.",
        )

    return FileResponse(
        path=file_path, media_type="application/pdf", filename=f"{report_id}"
    )


@router.post("/standalone-observation-report/", response_model=PDF)
async def generate_standalone_observation_report(
    background_tasks: BackgroundTasks,
    data: UploadFile = File(..., description="JSON file containing a pure JSON-LD observation array"),
    title: str = Form("Observation Report"),
    from_date: Optional[datetime.date] = Form(None),
    to_date: Optional[datetime.date] = Form(None),
    parcel_address: str = Form(""),
    parcel_identifier: str = Form(""),
    parcel_area: float = Form(0.0),
    parcel_lat: Optional[float] = Form(None),
    parcel_lng: Optional[float] = Form(None),
    farm_name: str = Form(""),
    farm_municipality: str = Form(""),
    farm_administrator: str = Form(""),
    farm_vat_id: str = Form(""),
    farm_contact_person: str = Form(""),
    farm_description: str = Form(""),
):
    """Generates an Observation Report PDF from a pure JSON-LD observation array.

    Unlike the other endpoints, no Farm Calendar lookups happen here and no
    authentication is required. Parcel and farm information must be supplied
    manually as form fields, and the observation data must be uploaded as a
    top-level JSON array (e.g. `[ {"@type": "Observation", ...}, ... ]`).
    """
    _check_period(from_date, to_date)
    uuid_v4 = str(uuid.uuid4())
    uuid_of_pdf = f"standalone/{uuid_v4}"

    parcel = ManualParcelInfo(
        address=parcel_address,
        identifier=parcel_identifier,
        area=parcel_area,
        lat=parcel_lat,
        lng=parcel_lng,
    )
    farm = ManualFarmInfo(
        name=farm_name,
        municipality=farm_municipality,
        administrator=farm_administrator,
        vatID=farm_vat_id,
        contactPerson=farm_contact_person,
        description=farm_description,
    )

    file_bytes = await data.read()

    background_tasks.add_task(
        run_report,
        process_standalone_observation_data,
        data=file_bytes,
        pdf_file_name=uuid_of_pdf,
        parcel=parcel,
        farm=farm,
        title=title,
        from_date=from_date,
        to_date=to_date,
    )

    return PDF(uuid=uuid_v4)


@router.post("/pesticides-report/", response_model=PDF)
async def generate_pesticides_report(
    background_tasks: BackgroundTasks,
    token: Account,
    pesticide_id: str = None,
    data: UploadFile = None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    parcel_id: str = None
):
    """Generates Pesticides Report PDF file."""
    _check_period(from_date, to_date)
    pesticide_id = _checked_id("pesticide_id", pesticide_id)
    parcel_id = _checked_id("parcel_id", parcel_id)
    uuid_v4, uuid_of_pdf = _new_report(token, data)

    data = await _uploaded(data)

    background_tasks.add_task(
        run_report,
        process_irrigation_fertilization_data,
        data=data,
        token=token,
        pdf_file_name=uuid_of_pdf,
        from_date=from_date,
        to_date=to_date,
        operation_id=pesticide_id,
        parcel_id=parcel_id,
        kind="protection",
    )

    return PDF(uuid=uuid_v4)


@router.post("/field-notebook/", response_model=PDF)
async def generate_field_notebook(
    background_tasks: BackgroundTasks,
    token: Account,
    parcel_id: str = None,
    from_date: datetime.date = None,
    to_date: datetime.date = None,
    # Activity section filters — all included by default
    include_irrigation: bool = True,
    include_fertilization: bool = True,
    include_pesticides: bool = True,
    include_observations: bool = True,
    # Quality certification — optional request body
    certification: Optional[QualityCertification] = None,
):
    """Generates a unified Field Notebook PDF for a farm parcel.

    Combines all agronomic activities in chronological order, aligned with
    European Field Notebook (farm diary) requirements:

    1. Farm & parcel information (name, VAT, contact, address, satellite map)
    2. Pest treatment activities (all CropProtectionOperations, chronological)
    3. Fertilization activities (all FertilizationOperations, chronological)
    4. Irrigation activities (all IrrigationOperations, chronological)
    5. Crop data & observations (all recorded observations + quality certification section)

    Requires Gatekeeper mode. Data is fetched from Farm Calendar via the proxy.
    Returns a UUID that can be polled via GET /{report_id}/.
    """
    if not settings.REPORTING_USING_GATEKEEPER:
        raise HTTPException(
            status_code=400,
            detail="Field Notebook report requires Gatekeeper mode.",
        )
    _check_period(from_date, to_date)
    parcel_id = _checked_id("parcel_id", parcel_id)

    uuid_v4 = str(uuid.uuid4())
    user_id = decode_jwt_token(token)["user_id"]
    uuid_of_pdf = f"{user_id}/{uuid_v4}"

    background_tasks.add_task(
        run_report,
        process_field_notebook_data,
        token=token,
        pdf_file_name=uuid_of_pdf,
        parcel_id=parcel_id,
        from_date=from_date,
        to_date=to_date,
        include_irrigation=include_irrigation,
        include_fertilization=include_fertilization,
        include_pesticides=include_pesticides,
        include_observations=include_observations,
        certification=certification,
    )

    return PDF(uuid=uuid_v4)
