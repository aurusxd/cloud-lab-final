from werkzeug.middleware.dispatcher import DispatcherMiddleware

from app import app
from smart_home.app import app as smart_home

application = DispatcherMiddleware(app, {app.config["SMART_HOME_PREFIX"]: smart_home})
