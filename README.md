# Reporting Service

:eu: *"This service was created in the context of OpenAgri project (https://horizon-openagri.eu/). OpenAgri has received funding from the EU’s Horizon Europe research and innovation programme under Grant Agreement no. 101134083."*
# Description

The reporting service generates .pdf reports based on information present in datasets.\
These datasets are required to conform to the OCSM (OpenAgri Common Semantic Model) as well as be JSON-LD compliant.

# Roadmap

High-level next steps for the Reporting Service:

- [ ] Implement PDF reports for irrigation fertilization
- [ ] Integrate with additional 3rd party Open Street Maps API for satelite images
- [ ] Update PDF reports design and tables to be more adaptive for different use cases
 
# Requirements
<ul>
    <li>git</li>
    <li>docker</li>
    <li>docker-compose</li>
</ul>

Docker version used during development: 27.0.3

# How the reports look

All PDF reports (field notebook, irrigation, fertilisation, crop protection, compost and animals) share one look,
defined in `app/utils/report_style.py`: the Lato font (bundled in `app/utils/fonts/`, SIL Open Font License, see
`Lato-OFL.txt`), the dashboard's colours, the OpenAgri header, the EU funding footer with page numbers, a title
block, key figures, section titles, light tables and a timeline. `app/utils/report_context.py` reads what the
reports need besides the records: the parcel, its farm and place, and names for products, machines and animals that
records refer to by id.

- Dates are written as "10 Apr 2026", and times in the parcel's local time (from its country; UTC when unknown).
- Amounts per hectare also show the total for the field, worked out from the parcel area.
- Parcel maps use OpenStreetMap tiles, with the parcel outlined, a scale bar and the credit OpenStreetMap requires.
- Records dated after the report is made are marked "Planned" and left out of totals.

# Installation

There are two ways to install this service, via docker or directly from source.

<h3> Deploying from source </h3>

When deploying from source, use python 3.12.\
Also, you should use a [venv](https://peps.python.org/pep-0405/) when doing this.

A list of libraries that are required for this service is present in the "requirements.txt" file.\
This service uses FastAPI as a web framework to serve APIs, alembic for database migrations, fpdf2 for\
.pdf generation, sqlalchemy for database ORM mapping and pytest for testing purposes.

The service reads its settings from environment variables only (it does not load a `.env` file itself), so export
the variables listed under Configuration below first. `alembic.ini` holds placeholders
(`postgresql://PGU:PGP@PGH:PGO/PGD`) that `entrypoint.sh` fills in from the `REPORTING_POSTGRES_*` variables; when
running by hand, set `sqlalchemy.url` to your database. Then, from the repository root, do what `entrypoint.sh` does:

```shell
alembic upgrade head
uvicorn --host 0.0.0.0 --port 8009 --app-dir=app main:app
```

<h3> Pre commit hook </h3>

When working on the code, install the developer tools as well (inside an activated venv); they are kept
out of `requirements.txt`, so the service's image doesn't carry them:
```shell
pip install -r requirements.txt -r requirements-dev.txt
```
run:
```shell
pre-commit install
```

When pre-commit enabled and installed, after every commit ruff and black formatters \
will be activated to resolve formatting of python files.
<h3> Deploying via docker </h3>

After installing <code> docker </code>, copy `.env.example` to `.env` and fill in the values (see Configuration
below; `compose.yaml` takes its settings from `.env`). Then you can run the following commands to run the application:

```
docker compose build
docker compose up
```

The application will be served on http://127.0.0.1:8009 (the `REPORTING_SERVICE_PORT` from `.env`; I.E. typing localhost:8009/docs in your browser will load the swagger documentation)

The full, current list of APIs is at `/docs` of a running service (for example http://127.0.0.1:8009/docs; the specification is at `/api/v1/openapi.json`)

<h3> Configuration </h3>

Settings come from environment variables (`app/core/config.py`); `.env.example` lists the ones to set.

| Variable | Default | Meaning |
|----------|---------|---------|
| `REPORTING_POSTGRES_USER`, `REPORTING_POSTGRES_PASSWORD`, `REPORTING_POSTGRES_DB`, `REPORTING_POSTGRES_HOST`, `REPORTING_POSTGRES_PORT` | required | PostgreSQL connection. With `compose.yaml` the host is the `reportingdb` service, which listens on `REPORTING_POSTGRES_PORT`. |
| `JWT_SIGNING_KEY` | required | Key that signs the service's own login tokens (used when Gatekeeper is off). |
| `JWT_ACCESS_TOKEN_EXPIRATION_TIME` | `240` | Lifetime of those tokens, in minutes. |
| `REPORTING_SERVICE_NAME`, `REPORTING_SERVICE_PORT` | `reporting`, `8006` | The port the service listens on (and compose publishes). Both are registered in Gatekeeper as `http://<name>:<port>/`. |
| `REPORTING_USING_GATEKEEPER` | `True` | `True`: tokens are checked by Gatekeeper, the report endpoints are registered there at start-up and data is read from Farm Calendar through Gatekeeper's proxy. `False`: the service's own users (`/api/v1/user/register/`, `/api/v1/login/access-token/`); report data must then be uploaded as `data`, and the field notebook is not available. |
| `REPORTING_GATEKEEPER_BASE_URL`, `REPORTING_GATEKEEPER_USERNAME`, `REPORTING_GATEKEEPER_PASSWORD` | `http://gatekeeper:8001/`, none, none | Gatekeeper address (ending in `/`) and the account the service registers its endpoints with. |
| `REPORTING_BACKEND_CORS_ORIGINS` | `["*"]` | Allowed CORS origins (the example uses `["*"]`). |
| `ENABLE_STRESS_TEST_NOTIFICATIONS`, `STRESS_TEST_CALLBACK_URL` | `False`, none | When both are set, the service POSTs `{"uuid": ..., "status": "ready"}` to the URL each time a PDF is ready. `compose.yaml` does not pass them to the container. |

Settings with defaults that `.env.example` leaves out: `REPORTING_FARMCALENDAR_BASE_URL`
(`api/proxy/farmcalendar/api/v1`, added to the Gatekeeper address), `REPORTING_OSM_TILE_URL` and
`REPORTING_OSM_USER_AGENT` (map tiles), and `PDF_DIRECTORY` (`user_reports/`, where PDFs are written).

# Documentation

Reports are made in the background: each POST answers with the report's `uuid` straight away, and
the PDF is then fetched with the GET endpoint below.

- `from_date` and `to_date` are both included in a report (a report up to today includes today's
  activities). A `from_date` later than `to_date` is refused with 422.
- Farm Calendar ids (`irrigation_id`, `fertilization_id`, `pesticide_id`, `operation_id`,
  `farm_animal_id`, `parcel_id`) must be UUIDs; anything else is refused with 422 before a report
  is queued.

<h3>GET</h3>

```
/api/v1/openagri-report/{report_id}/
```

## Path Params

### report_id
- **Type**: `uuid str`
- **Description**: UUID of the generated PDF file..


## Response

- 200: the generated PDF file.
- 202: the report is still being made; try again in a few seconds.
- 422 or 500: the report could not be made; `detail` says why (for example, the operation was
  deleted from Farm Calendar). 422 means the report can't be made from what was asked or found,
  500 an error in the reporting service or Farm Calendar.

<h3>POST</h3>

```
/api/v1/openagri-report/irrigation-report/
```

## Request Params

### irrigation_id
- **Type**: `uuid str`
- **Description**:  ID of irrigation operation for which PDF is generated (optional)

### data
- **Type**: `UploadFile`
- **Description**: API processes the data directly to generate the report if data passed. This parameter is not required and when it is, must be provided as an `UploadFile`.

- ### from_date
- **Type**: `date`
- **Description**:  Optional date filter (from which data is filtered)

- ### to_date
- **Type**: `date`
- **Description**:  Optional date filter (until which data is filtered)

- ### parcel_id
- **Type**: `str`
- **Description**:  Optional parcel filter.
- 
## Response

Response is uuid of generated PDF file.

<h3>POST</h3>

```
/api/v1/openagri-report/compost-report/
```

## Request Params 

### calendar_activity_type
- **Type**: `str`
- **Description**:  All Farm Calendar Observation Type values are possible as input (optional). If operation_id provided not used.
  (**Compost Operation** _calendar_activity_type_ is used to get all Compost Operations)

### operation_id
- **Type**: `uuid str`
- **Description**:  ID of operation for which PDF is generated (optional)

- ### from_date
- **Type**: `date`
- **Description**:  Optional date filter (from which data is filtered). With operation_id it filters that operation's observations and nested operations.

- ### to_date
- **Type**: `date`
- **Description**:  Optional date filter (until which data is filtered). With operation_id it filters that operation's observations and nested operations.

- ### parcel_id
- **Type**: `str`
- **Description**:  Optional parcel filter (When operation id not used).

![img.png](img.png)

### data
- **Type**: `UploadFile`
- **Description**: API processes the data directly to generate the report if data is passed. This parameter is not required and when it is, must be provided as an `UploadFile`.


## Response 
Response is uuid of generated PDF file.

<h3> Example usage </h3>

Compost and Irrigation Report APIs can be used with and without Gatekeeper support.
If Gatekeeper is used, data file param can be ignored.
When service is run without Gatekeeper data must be provided in .json file format.

<h3>POST</h3>

```shell

/api/v1/openagri-report/animal-report/

```

## Request Params

### farm_animal_id
- **Type**: `uuid str`
- **Description**:  ID of FarmAnimal record for which PDF is generated (optional). When a parcel is also given, the animal must be on that parcel, otherwise the report fails with 422.

### animal_group
- **Type**: `Optional[str]`
- **Description**: The group or category the animal belongs to. This is an optional string field, and it can be left as `None` if not applicable.

### name
- **Type**: `Optional[str]`
- **Description**: The name of the animal. It is an optional string field, and if no name is provided, it can be set to `None`.

### parcel
- **Type**: `Optional[UUID4]`
- **Description**: A unique identifier for a parcel, represented as a UUID4. This is an optional field that can be left empty if not required. Same filter as `parcel_id`; `parcel_id` wins when both are given.

### status
- **Type**: `Optional[int]`
- **Description**: The status code associated with the animal or the transaction. It is an optional integer field. If not specified, it defaults to `None`.

- ### from_date
- **Type**: `date`
- **Description**:  Optional date filter; limits the animals' activities in the report (not the list of animals).

- ### to_date
- **Type**: `date`
- **Description**:  Optional date filter; limits the animals' activities in the report (not the list of animals).

- ### parcel_id
- **Type**: `str`
- **Description**:  Optional parcel filter. Only animals on this parcel are reported, also for `farm_animal_id` and an uploaded `data` file.

### data
- **Type**: `UploadFile`
- **Description**: API processes the data directly to generate the report if data passed. This parameter is not required and when it is, must be provided as an `UploadFile`.

The Animal Report API can be used with or without Gatekeeper support:

With Gatekeeper: The data file parameter can be ignored.
Without Gatekeeper: Data must be provided in JSON file format.
If no data file is provided and Gatekeeper is enabled, the API fetches data from the Farm Calendar service through Gatekeeper. The request is made with the provided filters, and the system retrieves the necessary animal data.

If a valid JSON file is uploaded, the API processes the data directly to generate the report

## Response

Response is uuid of generated PDF file.

<h3>POST</h3>

```
/api/v1/openagri-report/pesticides-report/
```

## Request Params

### pesticide_id
- **Type**: `uuid str`
- **Description**:  ID of Pesticide operation for which PDF is generated (optional)

### data
- **Type**: `UploadFile`
- **Description**: API processes the data directly to generate the report if data passed. This parameter is not required and when it is, must be provided as an `UploadFile`.

- ### from_date
- **Type**: `date`
- **Description**:  Optional date filter (from which data is filtered)

- ### to_date
- **Type**: `date`
- **Description**:  Optional date filter (until which data is filtered)

- ### parcel_id
- **Type**: `str`
- **Description**:  Optional parcel filter.
- 
## Response

Response is uuid of generated PDF file.

<h3>POST</h3>


```
/api/v1/openagri-report/fertilization-report/
```

## Request Params

### fertilization_id
- **Type**: `uuid str`
- **Description**:  ID of fert operation for which PDF is generated (optional)

### data
- **Type**: `UploadFile`
- **Description**: API processes the data directly to generate the report if data passed. This parameter is not required and when it is, must be provided as an `UploadFile`.

- ### from_date
- **Type**: `date`
- **Description**:  Optional date filter (from which data is filtered)

- ### to_date
- **Type**: `date`
- **Description**:  Optional date filter (until which data is filtered)

- ### parcel_id
- **Type**: `str`
- **Description**:  Optional parcel filter.
- 
## Response

Response is uuid of generated PDF file.

<h3>POST</h3>

```
/api/v1/openagri-report/standalone-observation-report/
```

This endpoint is intended for environments where **no Farm Calendar service is available**.
Unlike the other endpoints, **no authentication is required** (no Bearer token), no Farm
Calendar lookups are performed, and parcel/farm information must be supplied manually
as multipart form fields. The observation payload must be a **pure JSON-LD observation
array** (top-level `[ ... ]`), not the `{"@graph": [...]}` envelope used by the other
endpoints.

The generated PDF is stored under a shared `standalone/` folder (not scoped per user),
and is retrieved via a dedicated unauthenticated GET endpoint (see below).

## Request Params

### data
- **Type**: `UploadFile` (required)
- **Description**: A JSON file whose top-level structure is an array of JSON-LD
  observation objects (e.g. `[ {"@type": "Observation", ...}, ... ]`). Each item is
  validated against the `CropObservation` schema.

### title
- **Type**: `str`
- **Description**: Report title shown on the PDF (default: `"Observation Report"`).

### from_date
- **Type**: `date`
- **Description**: Optional reporting period start; only used in the header.

### to_date
- **Type**: `date`
- **Description**: Optional reporting period end; only used in the header.

### parcel_address
- **Type**: `str`
- **Description**: Free-text parcel address shown in the Farm Details section.

### parcel_identifier
- **Type**: `str`
- **Description**: Parcel identifier shown in the Farm Details section.

### parcel_area
- **Type**: `float`
- **Description**: Parcel area in m². Optional.

### parcel_lat
- **Type**: `float`
- **Description**: Parcel latitude. When both `parcel_lat` and `parcel_lng` are
  provided, an OpenStreetMap map centred on that point, with a pin, is embedded in the report (network permitting).

### parcel_lng
- **Type**: `float`
- **Description**: Parcel longitude. See `parcel_lat`.

### farm_name / farm_municipality / farm_administrator / farm_vat_id / farm_contact_person / farm_description
- **Type**: `str`
- **Description**: Manual farm fields displayed in the Farm Details section.

## Response

Response is uuid of generated PDF file.

<h3>GET</h3>

```
/api/v1/openagri-report/standalone-observation-report/{report_id}/
```

Retrieve a previously generated standalone-observation PDF. **No authentication
required.** Returns the PDF with status 200 when ready, 202 while generation is
still in progress, or 422/500 with the reason in `detail` if it could not be made.

### report_id
- **Type**: `uuid str`
- **Description**: UUID returned by the standalone-observation POST.

<h3> Example usage </h3>

```shell
# No --token needed for the standalone-observation endpoint:
python3 scripts/report_client.py --type standalone-observation \
    --file scripts/standalone_observation_data.json \
    --title "Compost B-42 Observations" \
    --from-date 2025-10-10 --to-date 2025-10-12 \
    --parcel-address "Country: GR | City: Athens | Postcode: 10000" \
    --parcel-identifier "PARCEL-B42" \
    --parcel-area 12500 \
    --parcel-lat 37.9838 --parcel-lng 23.7275 \
    --farm-name "Demo Farm" \
    --farm-municipality "Athens" \
    --farm-administrator "John Doe" \
    --farm-vat-id "EL123456789" \
    --farm-contact-person "Jane Roe" \
    --farm-description "Demonstration compost farm."
```

<h3>POST</h3>

```
/api/v1/openagri-report/field-notebook/
```

Generates a unified Field Notebook PDF aligned with European Field Notebook (farm diary) requirements. The report combines farm/parcel information, the crop season (start and end of cultivation, planting, harvest), and all agronomic activities (pest treatment, fertilization, irrigation) plus observations, in chronological order.

**Requires Gatekeeper mode.** Data is fetched from Farm Calendar via the proxy; requests without Gatekeeper enabled return HTTP 400.

## Request Params

### parcel_id
- **Type**: `str`
- **Description**: Optional parcel filter.

### from_date
- **Type**: `date`
- **Description**: Optional date filter (from which data is filtered).

### to_date
- **Type**: `date`
- **Description**: Optional date filter (until which data is filtered).

### include_irrigation
- **Type**: `bool`
- **Description**: Include the Irrigation section. Defaults to `true`.

### include_fertilization
- **Type**: `bool`
- **Description**: Include the Fertilisation section. Defaults to `true`.

### include_pesticides
- **Type**: `bool`
- **Description**: Include the Crop protection section. Defaults to `true`.

### include_observations
- **Type**: `bool`
- **Description**: Include the Observations section. Defaults to `true`.

### certification
- **Type**: `QualityCertification` (optional request body)
- **Description**: Optional quality certification details, rendered in their own Quality certification section. Fields (all optional): `cert_type`, `cert_number`, `cert_issuing_body`, `cert_issue_date`, `cert_expiry_date`, `cert_notes`.

## Response

Response is uuid of generated PDF file, pollable via `GET /{report_id}/`.

<h2>Pytest</h2>
Pytest can be run on the same machine the service has been deployed to by moving into the app dir and running:

```
pytest
```

This will run all tests and return success values for each api tested in the terminal. `ruff check .` (from the
repository root) checks the code with the rules in `ruff.toml`; GitHub runs both on every push and pull request
(`.github/workflows/tests.yml`).

<h3>These tests will NOT result in generated .pdf files.</h3>

## Working examples
You can find working examples for animal, irrigation, compost, pesticides, fertilization and standalone-observation reports generation in the following pages:

[Script](scripts/report_client.py)

## Contributing

We welcome first-time contributions!

See our [Contributing Guide](CONTRIBUTING.md). Please report security problems privately, as described in [SECURITY.md](SECURITY.md), and follow the [code of conduct](CODE_OF_CONDUCT.md).

You can also open an issue to discuss ideas.

Reporting Service is part of OpenAgri project, building tools for agriculture & climate data. Your contribution helps farmers and researchers.

# License
This project is licensed under the Apache License 2.0 — see the [LICENSE](LICENSE) file for details.
