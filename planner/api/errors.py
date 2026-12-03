"""Translate planner and validation errors into a consistent JSON response."""

from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_handler

from planner.services.errors import PlannerError


def exception_handler(exc, context):
    if isinstance(exc, PlannerError):
        return Response({"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
                        status=exc.status_code)
    response = drf_handler(exc, context)
    if response is not None:
        code = "validation_error" if response.status_code == 400 else getattr(exc, "default_code", "error")
        response.data = {"error": {"code": code, "message": "Invalid request." if code == "validation_error"
                                   else str(getattr(exc, "detail", exc)),
                                   "details": response.data}}
    return response
