# coding=utf-8
"""The search of the list looks for the term as it was typed, without decoding it a second time. See #9371.

``FilterPlugin.get_list_queryset`` ran ``urllib.parse.unquote_plus`` over ``request.GET['_q_']``, a value Django had
already decoded (``xadmin/plugins/filters.py:198``): ``?_q_=x%2541y`` reaches the filter as ``x%41y`` and was searched as
``xAy``; ``?_q_=a%2Bb`` reaches it as ``a+b`` and was searched as ``a b``. The same filter defines the set of the batch
action with "select all" and the value the search box shows again (``admin_view.search_query``).

Each rule is proved against the ``Ranked`` admin (``search_fields = ('name',)``) with a row that holds
the literal text and, when the decoded text can live in a name, a second row that holds it, so a wrong decoding changes the
answer. The rows listed are read from ``response.context['cl'].result_list`` (the box of the search echoes the term, so the HTML
cannot tell a listed row from the echo).

The client is built with ``raise_request_exception=False`` so a 500 shows up as a status to compare, and the red fails on
the assertion instead of erroring on the exception.

    python runtests.py test_xadmin.test_list_search_term
    # in the host project's container:
    docker compose exec -T django bash -c \\
        'cd /opt/project/packages/django-xadmin && /opt/project/pyenv/bin/python runtests.py -v 2 test_xadmin.test_list_search_term'
"""
import html
import re

from django.test import TestCase

from test_xadmin.fixtureapp.models import Ranked
from test_xadmin.test_invalid_post_input import _ClientMixin, _names, _staff

RANKED_URL = '/xadmin/xadmin_fixture/ranked/'
SEARCH_BOX = re.compile(r'id="searchbar"[^>]*value="([^"]*)"')

# (valor enviado em `_q_`, texto que chega ao filtro, texto que a dupla decodificação antiga buscava, ou None)
PERCENT_CASES = (
    ('x%2541y', 'x%41y', 'xAy'),
    ('%25e9', '%e9', '�'),
    ('%25c3%25a9', '%c3%a9', 'é'),
    # o byte NUL não cabe no nome de uma linha: o texto antigo não tem linha, e o caso confere só que a literal é listada
    ('%2500', '%00', None),
)


class ListSearchTermTests(_ClientMixin, TestCase):
    """The list of the ``Ranked`` admin under ``?_q_=<term>``, for a user who can see and change it."""

    @classmethod
    def setUpTestData(cls):
        cls.lister = _staff('search-lister', 'view_ranked', 'change_ranked')
        cls.rows = {}
        for literal, decoded in [(c[1], c[2]) for c in PERCENT_CASES] + [('k+l', 'k l'), ('100%', None)]:
            cls.rows[('literal', literal)] = Ranked.objects.create(name=f'row <{literal}> end')
            if decoded:
                cls.rows[('decoded', literal)] = Ranked.objects.create(name=f'row <{decoded}> end')
        # contém `100` sem o `%`: um filtro que tratasse `%` como curinga listaria esta linha no caso `100%25` (AC-9371-3)
        cls.hundred_x = Ranked.objects.create(name='row <100x> end')
        cls.zeta_omega = Ranked.objects.create(name='zeta omega')
        cls.zeta_only = Ranked.objects.create(name='zeta alone')
        cls.omega_only = Ranked.objects.create(name='omega alone')
        cls.first = Ranked.objects.create(name='first')

    def _listed(self, query):
        """Primary keys of the rows the list shows for ``?_q_=<query>`` (``query`` is the raw text after ``_q_=``)."""
        response = self._client_for(self.lister).get(f'{RANKED_URL}?_q_={query}')
        self.assertEqual(response.status_code, 200, msg='the list must answer the search')
        return response, {row.pk for row in response.context['cl'].result_list}

    def test_percent_and_hex_term_lists_the_rows_with_the_literal_text(self):
        """AC-9371-1: o termo com `%` e hexadecimal lista o texto literal, não o decodificado."""
        for sent, literal, decoded in PERCENT_CASES:
            with self.subTest(term=literal):
                _, listed = self._listed(sent)
                # pré-condição positiva: a linha com o texto literal existe e é listada
                self.assertIn(self.rows[('literal', literal)].pk, listed,
                              msg='the row that holds the literal text must be listed')
                # o NUL do `%00` decodificado casa tudo no SQLite (o `LIKE` termina no NUL), o banco da suíte (test_xadmin/settings.py:21): a linha sem o texto não entra
                self.assertNotIn(self.first.pk, listed, msg='a row without the literal text must not be listed')
                if decoded:
                    self.assertNotIn(self.rows[('decoded', literal)].pk, listed,
                                     msg='the row that holds only the decoded text must not be listed')

    def test_plus_sent_as_percent_2b_is_searched_as_a_plus(self):
        """AC-9371-2: o `+` enviado como `%2B` é buscado como `+`, não como espaço."""
        _, listed = self._listed('k%2Bl')
        self.assertIn(self.rows[('literal', 'k+l')].pk, listed, msg='the row with the plus must be listed')
        self.assertNotIn(self.rows[('decoded', 'k+l')].pk, listed, msg='the row with a space must not be listed')

    def test_single_term_without_percent_hex_or_plus_keeps_listing_its_rows(self):
        """AC-9371-3: o termo único sem `%`+hex nem `+` (`first`, `100%25`) segue listando as linhas que o contêm."""
        _, listed = self._listed('first')
        self.assertEqual(listed, {self.first.pk})
        # `100%` não é `%` seguido de hexadecimal: segue buscado como está
        _, listed = self._listed('100%25')
        self.assertEqual(listed, {self.rows[('literal', '100%')].pk},
                         msg='the percent must be a plain character: the row with `100x` must not be listed')

    def test_two_terms_keep_listing_only_the_rows_with_both(self):
        """AC-9371-4: dois termos (espaço, `+` cru ou `%20`) seguem listando só as linhas que contêm os dois."""
        for sent in ('zeta omega', 'zeta+omega', 'zeta%20omega'):
            with self.subTest(sent=sent):
                _, listed = self._listed(sent)
                self.assertEqual(listed, {self.zeta_omega.pk},
                                 msg='only the row that holds both terms is listed, not the ones with one')

    def test_search_box_shows_the_term_as_typed(self):
        """AC-9371-5: a caixa de busca mostra o termo digitado (`x%41y`, `a+b`), não o decodificado."""
        for sent, shown in (('x%2541y', 'x%41y'), ('a%2Bb', 'a+b')):
            with self.subTest(sent=sent):
                response, _ = self._listed(sent)
                found = SEARCH_BOX.search(response.content.decode())
                self.assertIsNotNone(found, msg='the list must render the search box')
                self.assertEqual(html.unescape(found.group(1)), shown)
        # controle: um termo simples volta como foi enviado
        response, _ = self._listed('first')
        found = SEARCH_BOX.search(response.content.decode())
        self.assertIsNotNone(found, msg='the list must render the search box')
        self.assertEqual(html.unescape(found.group(1)), 'first')

    def test_select_across_acts_only_on_the_rows_of_the_literal_term(self):
        """AC-9371-6: "selecionar todos" numa busca com `%`+hex age só nas linhas do termo literal."""
        before = _names(Ranked)
        response = self._client_for(self.lister).post(
            f'{RANKED_URL}?_q_=x%2541y', {'action': 'mark_seen', '_selected_action': ['abc'], 'select_across': '1'})
        self.assertEqual(response.status_code, 302)
        after = _names(Ranked)
        literal, decoded = self.rows[('literal', 'x%41y')], self.rows[('decoded', 'x%41y')]
        # pré-condição positiva: a linha do texto literal foi atingida pela ação
        self.assertEqual(after[literal.pk], 'seen', msg='the action must act on the row of the literal term')
        self.assertEqual(after[decoded.pk], before[decoded.pk], msg='the row of the decoded text must be left alone')
        self.assertEqual(after[self.first.pk], before[self.first.pk])
