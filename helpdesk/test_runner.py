"""The test runner (owner: Jack).

Two-factor login is on unless someone deliberately switches it off (settings.py). Almost every
test logs in as an admin and isn't about two-factor, so while `manage.py test` runs it is switched
off here. The two-factor tests switch it back on themselves with override_settings.

Only Django's test command loads this. The live site never does, so it can't switch anything off.
"""

from django.test import override_settings
from django.test.runner import DiscoverRunner


class TestRunner(DiscoverRunner):
    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        self._two_factor_off = override_settings(TWO_FACTOR_ENFORCED=False)
        self._two_factor_off.enable()

    def teardown_test_environment(self, **kwargs):
        self._two_factor_off.disable()
        super().teardown_test_environment(**kwargs)
