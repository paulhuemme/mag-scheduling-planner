from .units import DEFAULT_UNIT, UNITS_BY_SLUG, _current_unit


class SchedulingUnitMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _current_unit.set(DEFAULT_UNIT)
        try:
            return self.get_response(request)
        finally:
            _current_unit.reset(token)

    def process_view(self, request, view_func, view_args, view_kwargs):
        namespace = request.resolver_match.namespace
        slug = namespace if namespace in UNITS_BY_SLUG else DEFAULT_UNIT
        _current_unit.set(slug)
        request.current_app = namespace
        request.scheduling_unit = UNITS_BY_SLUG[slug]
