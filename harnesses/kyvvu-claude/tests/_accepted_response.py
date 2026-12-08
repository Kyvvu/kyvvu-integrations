"""A successful HTTP response for reporting tests."""

from io import BytesIO


class AcceptedResponse(BytesIO):
    status = 201
