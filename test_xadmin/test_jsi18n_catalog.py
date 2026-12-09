# coding=utf-8
"""The JS catalog of the admin (``AdminSite.i18n_javascript``) leaves the settings list alone. See #8418.

The method added ``django.contrib.admin`` and ``xadmin`` to the list of
``XADMIN_I18N_JAVASCRIPT_PACKAGES`` itself (``AdminSite.i18n_javascript`` before #8418), so the setting grew two items per
request while the process lived, even when the request ended in an error, and every request to the catalog
got dearer than the last. These tests pin what must not change (the catalog is built from the setting, then
``django.contrib.admin``, then ``xadmin``; a value without ``extend`` is still refused; a mutable sequence that is
not a list is still served) and what must (the setting is not touched; the same setting builds the same list).

The list that reaches ``JavaScriptCatalog`` is observed by a spy over ``JavaScriptCatalog.as_view`` (the method
imports the class inside the call, ``xadmin/sites.py:691``, so patching the class attribute is seen). The spy copies
the list at call time, because the old code kept growing the very same object. The setting is built by
``override_settings``, which keeps the object it receives: the tests can look at the object after the request.

    python runtests.py test_xadmin.test_jsi18n_catalog
    # in the host project's container:
    docker compose exec -T django bash -lc \\
        'cd /opt/project/packages/django-xadmin && /opt/project/pyenv/bin/python runtests.py -v 2 test_xadmin.test_jsi18n_catalog'
"""
from collections import UserList
from unittest import mock

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

SETTING = 'XADMIN_I18N_JAVASCRIPT_PACKAGES'
# a lista que o admin acrescenta depois da do setting, nesta ordem (AdminSite.i18n_javascript, xadmin/sites.py)
ADMIN_TAIL = ['django.contrib.admin', 'xadmin']


class _CatalogSpy:
    """Records, per request, the list of packages handed to ``JavaScriptCatalog.as_view``."""

    def __init__(self):
        self.calls = []

    def as_view(self, **kwargs):
        # cópia na hora da chamada: o código antigo seguia estendendo o mesmo objeto
        self.calls.append(list(kwargs['packages']))
        return lambda request: HttpResponse('catalog')


class _CatalogMixin:
    """Helpers to request the catalog through the global ``site`` of the package."""

    def _request(self):
        from xadmin.sites import site
        return site.i18n_javascript(RequestFactory().get('/xadmin/jsi18n/'))

    def _spied_requests(self, count):
        """Request the catalog ``count`` times and return the lists that reached the catalog view."""
        from django.views.i18n import JavaScriptCatalog
        spy = _CatalogSpy()
        with mock.patch.object(JavaScriptCatalog, 'as_view', spy.as_view):
            for _ in range(count):
                self._request()
        # pré-condição positiva: o espião viu um pedido por chamada
        self.assertEqual(len(spy.calls), count, msg='the spy must see one catalog per request')
        return spy.calls


class SettingIsNotAlteredTest(_CatalogMixin, SimpleTestCase):
    """AC-8418-1, AC-8418-6: the configured list keeps its content, with the real catalog view."""

    def test_list_setting_is_not_altered_by_a_request(self):
        """AC-8418-1: a request to the catalog leaves the configured list as it was."""
        value = ['xadmin']
        with override_settings(**{SETTING: value}):
            response = self._request()
            self.assertEqual(response.status_code, 200, msg='the real catalog must be served')
            self.assertEqual(value, ['xadmin'], msg='the request must not extend the configured list')
            self.assertIs(getattr(settings, SETTING), value)

    def test_list_setting_is_not_altered_by_a_failing_request(self):
        """AC-8418-1: a request that ends in an error (package not installed) leaves the list as it was."""
        value = ['xadmin', 'not_installed_xyz']
        with override_settings(**{SETTING: value}):
            with self.assertRaises(ValueError, msg='the package is not installed: the catalog must fail') as ctx:
                self._request()
            self.assertIn('not_installed_xyz', str(ctx.exception))
            self.assertEqual(value, ['xadmin', 'not_installed_xyz'],
                             msg='the failing request must not extend the configured list')

    def test_mutable_non_list_setting_is_not_altered_by_a_request(self):
        """AC-8418-1: the same for a mutable sequence that is not a list (it has ``extend``)."""
        value = UserList(['xadmin'])
        with override_settings(**{SETTING: value}):
            response = self._request()
            self.assertEqual(response.status_code, 200, msg='the real catalog must be served')
            self.assertEqual(list(value), ['xadmin'], msg='the request must not extend the configured sequence')

    def test_mutable_non_list_setting_is_served_without_configuration_error(self):
        """AC-8418-6: a UserList setting is still served, without a configuration error."""
        value = UserList(['xadmin'])
        with override_settings(**{SETTING: value}):
            response = self._request()
        self.assertEqual(response.status_code, 200, msg='a mutable non-list sequence must still be accepted')
        self.assertTrue(response.content, msg='the catalog must have a body')


class CatalogPackagesTest(_CatalogMixin, SimpleTestCase):
    """AC-8418-2, AC-8418-3, AC-8418-5: the list that reaches the catalog view."""

    def test_first_request_with_a_new_value_builds_setting_then_admin_then_xadmin(self):
        """AC-8418-2: the 1st request after a new value gets its packages, then the admin one, then xadmin."""
        with override_settings(**{SETTING: ['xadmin', 'django.contrib.auth']}):
            self.assertEqual(self._spied_requests(1)[0], ['xadmin', 'django.contrib.auth'] + ADMIN_TAIL)

    def test_first_request_after_an_in_place_change_uses_the_changed_content(self):
        """AC-8418-2: an item added in place, before the request, is part of the list the request builds."""
        value = ['xadmin']
        with override_settings(**{SETTING: value}):
            value.append('django.contrib.auth')
            self.assertEqual(self._spied_requests(1)[0], ['xadmin', 'django.contrib.auth'] + ADMIN_TAIL)

    def test_first_request_after_swapping_the_setting_uses_the_new_value(self):
        """AC-8418-2: swapping the setting between two requests, the 1st request with the new value uses it."""
        with override_settings(**{SETTING: ['xadmin']}):
            self.assertEqual(self._spied_requests(1)[0], ['xadmin'] + ADMIN_TAIL)
        with override_settings(**{SETTING: ['django.contrib.auth']}):
            self.assertEqual(self._spied_requests(1)[0], ['django.contrib.auth'] + ADMIN_TAIL)

    def test_repeated_requests_build_the_same_list(self):
        """AC-8418-3: the same setting, requested again, builds the list of the previous request."""
        with override_settings(**{SETTING: ['xadmin', 'django.contrib.auth']}):
            calls = self._spied_requests(3)
        expected = ['xadmin', 'django.contrib.auth'] + ADMIN_TAIL
        self.assertEqual(calls[0], expected, msg='precondition: the 1st request builds the documented list')
        self.assertEqual(calls[1], calls[0], msg='the 2nd request must build the list of the 1st')
        self.assertEqual(calls[2], calls[0], msg='the 3rd request must build the list of the 1st')

    def test_repeated_requests_with_a_mutable_non_list_build_the_same_list(self):
        """AC-8418-3: the same for a mutable sequence that is not a list."""
        with override_settings(**{SETTING: UserList(['xadmin', 'django.contrib.auth'])}):
            calls = self._spied_requests(3)
        expected = ['xadmin', 'django.contrib.auth'] + ADMIN_TAIL
        self.assertEqual(calls[0], expected, msg='precondition: the 1st request builds the documented list')
        self.assertEqual(calls[1], calls[0], msg='the 2nd request must build the list of the 1st')
        self.assertEqual(calls[2], calls[0], msg='the 3rd request must build the list of the 1st')

    def test_unset_setting_builds_only_the_admin_packages_in_two_requests(self):
        """AC-8418-5: without the setting, the catalog is built only with django.contrib.admin and xadmin."""
        with override_settings():
            if hasattr(settings, SETTING):
                delattr(settings, SETTING)
            self.assertFalse(hasattr(settings, SETTING), msg='precondition: the setting is not defined')
            calls = self._spied_requests(2)
        self.assertEqual(calls, [ADMIN_TAIL, ADMIN_TAIL])


class SettingTypeTest(_CatalogMixin, SimpleTestCase):
    """AC-8418-4: a value without ``extend`` is still refused when the catalog is requested."""

    def test_value_without_extend_is_refused_with_a_configuration_error(self):
        """AC-8418-4: a tuple, a text or None raise ImproperlyConfigured with the message of today."""
        for label, value in (('tuple', ('xadmin',)), ('text', 'xadmin'), ('None', None)):
            with self.subTest(value=label):
                with override_settings(**{SETTING: value}):
                    with self.assertRaises(ImproperlyConfigured, msg=f'{label} must be refused') as ctx:
                        self._request()
                message = str(ctx.exception)
                self.assertIn('Expected list type', message, msg=f'{label}: the message of today')
                self.assertIn(SETTING, message, msg=f'{label}: the message names the setting')
