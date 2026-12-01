"""Azure Functions entry point (Python v2 programming model)."""

import json
import os

import azure.functions as func

from relay.handler import handle

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)


@app.route(route="alerts", methods=["POST"])
def alerts(req: func.HttpRequest) -> func.HttpResponse:
    result = handle(req.get_body(), os.environ)
    return func.HttpResponse(json.dumps(result.body), status_code=result.status, mimetype="application/json")


@app.route(route="health", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def health(req: func.HttpRequest) -> func.HttpResponse:
    return func.HttpResponse('{"status":"ok"}', mimetype="application/json")
