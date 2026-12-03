"""Pydantic response models: an explicit field whitelist, nothing else.

Every model sets ``extra="forbid"`` and none of them enables ``from_attributes``,
so an ORM row can never be dumped straight into the response: values are copied
field by field in :mod:`app.service`. A column added later to the database
therefore cannot leak into the API by accident.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ConnectState = Literal["can_connect", "requested", "own_resource", "need_auth", "closed"]


class PublisherOut(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    short_name: str
    logo_url: str
    industry_tags: list[str]
    street_name: str
    verified: bool
    resource_count: int = Field(ge=0)


class ViewerStateOut(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    connect_state: ConnectState
    my_request_id: str | None = None


class ResourceDetailOut(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    type: str
    category: str
    title: str
    description: str
    tags: list[str]
    images: list[str]
    publisher: PublisherOut
    view_count: int = Field(ge=0)
    connect_count: int = Field(ge=0)
    published_at: datetime | None
    expire_at: datetime | None
    viewer_state: ViewerStateOut
    status: str | None = None
    reject_reason: str | None = None


class ConnectRequestCreated(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    status: str
