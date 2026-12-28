import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from solar.documents.models import (
    AndamentoDoProjeto,
    ClientProject,
    EnergisaProject,
    ListaDeMateriais,
    StringFotovoltaica,
)
from solar.documents.utils import VOLTAGEM_CHOICES

User = get_user_model()


def _criar_usuario(email, **extra):
    defaults = {'name': 'Usuario Teste'}
    defaults.update(extra)
    fields = {f.name for f in User._meta.concrete_fields}
    kwargs = {k: v for k, v in defaults.items() if k in fields}
    return User.objects.create_user(email=email, password='Password123!', **kwargs)


def _criar_projeto(owner, codigo='CLI-STR-1', exige_strings=False, status=None, grupo='coelba'):
    projeto = ClientProject.objects.create(
        codigoCliente=codigo,
        created_by=owner,
        nomeTitular='TITULAR STRINGS',
        classe='Residencial',
        tipoDocumento='PF',
        voltagem=VOLTAGEM_CHOICES[0][0],
        email='titular@example.com',
        telefone='79999999999',
        cep='49000-000',
        rua='Rua A',
        numero='10',
        bairro='Centro',
        cidade='Aracaju',
        latGraus=-10,
        latMin=54,
        latSeg=40,
        longGraus=-37,
        longMin=4,
        longSeg=18,
        status=status or AndamentoDoProjeto.ANALISE_DE_DOCUMENTOS.value,
        grupo=grupo,
    )
    if exige_strings:
        ClientProject.objects.filter(pk=projeto.pk).update(exige_strings=True)
        projeto.refresh_from_db()
    return projeto


@pytest.mark.django_db
def test_post_objeto_lista_atomica_e_validacao():
    dono = _criar_usuario('dono_str@example.com')
    projeto = _criar_projeto(dono)
    api = APIClient()
    api.force_authenticate(user=dono)
    url = f'/api/v1/projects/{projeto.pk}/strings/'

    resp_get = api.get(url)
    assert resp_get.status_code == 200
    assert resp_get.data == []

    resp_obj = api.post(
        url,
        {'quantidade_modulos': 10, 'fabricante': 'JA SOLAR', 'modelo': '625W'},
        format='json',
    )
    assert resp_obj.status_code == 201
    assert resp_obj.data['project'] == projeto.pk

    resp_list = api.post(
        url,
        [
            {'quantidade_modulos': 8, 'fabricante': 'CANADIAN', 'modelo': '550W'},
            {'quantidade_modulos': 8, 'fabricante': 'CANADIAN', 'modelo': '550W'},
        ],
        format='json',
    )
    assert resp_list.status_code == 201
    assert StringFotovoltaica.objects.filter(project=projeto).count() == 3

    # 1 item inválido na lista aborta o lote inteiro
    resp_atomic = api.post(
        url,
        [
            {'quantidade_modulos': 10, 'fabricante': 'JA SOLAR', 'modelo': '625W'},
            {'quantidade_modulos': 0, 'fabricante': '   ', 'modelo': ''},
        ],
        format='json',
    )
    assert resp_atomic.status_code == 400
    assert StringFotovoltaica.objects.filter(project=projeto).count() == 3


@pytest.mark.django_db
def test_strings_resumo_e_payload_enxuto_na_listagem():
    dono = _criar_usuario('dono_res@example.com')
    projeto = _criar_projeto(dono, 'CLI-RES', exige_strings=True)
    ListaDeMateriais.objects.create(
        project=projeto,
        tipo='Modulo',
        marca='JA SOLAR',
        modelo='625W',
        quantidade=10,
        potencia='625',
    )
    StringFotovoltaica.objects.create(
        project=projeto, quantidade_modulos=6, fabricante='JA SOLAR', modelo='625W'
    )

    api = APIClient()
    api.force_authenticate(user=dono)

    resp_det = api.get(f'/api/v1/projects/{projeto.pk}/')
    assert resp_det.status_code == 200
    assert resp_det.data['strings_resumo'] == {
        'total_strings': 1,
        'total_modulos_strings': 6,
        'total_modulos_lista': 10,
        'confere': False,
    }
    assert resp_det.data['strings_pendentes'] is False

    StringFotovoltaica.objects.create(
        project=projeto, quantidade_modulos=4, fabricante='JA SOLAR', modelo='625W'
    )
    resp_det_ok = api.get(f'/api/v1/projects/{projeto.pk}/')
    assert resp_det_ok.data['strings_resumo']['confere'] is True

    resp_list = api.get('/api/v1/projects/')
    assert resp_list.status_code == 200
    itens = resp_list.data['results'] if isinstance(resp_list.data, dict) else resp_list.data
    item = next(x for x in itens if x['id'] == projeto.pk)
    assert 'strings_pendentes' in item
    assert 'strings' not in item
    assert 'strings_resumo' not in item


@pytest.mark.django_db
def test_obrigatoriedade_bloqueia_avanco_mas_libera_reprovado_e_legado():
    admin = _criar_usuario('admin_str@example.com', is_admin=True)
    dono = _criar_usuario('dono_obrig@example.com')
    novo = _criar_projeto(dono, 'CLI-NOVO', exige_strings=True)
    legado = _criar_projeto(dono, 'CLI-LEGADO', exige_strings=False)

    api = APIClient()
    api.force_authenticate(user=admin)

    # editable=False ignora tentativa de desligar exige_strings pela API
    api.patch(f'/api/v1/projects/{novo.pk}/', {'exige_strings': False}, format='json')
    novo.refresh_from_db()
    assert novo.exige_strings is True

    resp_block = api.patch(
        f'/api/v1/projects/{novo.pk}/',
        {'status': AndamentoDoProjeto.EXECUCAO.value},
        format='json',
    )
    assert resp_block.status_code == 400

    resp_rep = api.patch(
        f'/api/v1/projects/{novo.pk}/',
        {'status': AndamentoDoProjeto.REPROVADO.value},
        format='json',
    )
    assert resp_rep.status_code == 200

    resp_leg = api.patch(
        f'/api/v1/projects/{legado.pk}/',
        {'status': AndamentoDoProjeto.EXECUCAO.value},
        format='json',
    )
    assert resp_leg.status_code == 200

    StringFotovoltaica.objects.create(
        project=novo, quantidade_modulos=10, fabricante='JA', modelo='625W'
    )
    resp_ok = api.patch(
        f'/api/v1/projects/{novo.pk}/',
        {'status': AndamentoDoProjeto.EXECUCAO.value},
        format='json',
    )
    assert resp_ok.status_code == 200


@pytest.mark.django_db
def test_permissoes_e_delete_ultima_string_409():
    admin = _criar_usuario('admin_perm@example.com', is_admin=True)
    tecnico = _criar_usuario('tec_perm@example.com', is_tecnico=True)
    dono = _criar_usuario('dono_perm@example.com')
    outro = _criar_usuario('outro_perm@example.com')

    projeto = _criar_projeto(dono, 'CLI-PERM', exige_strings=True)
    s1 = StringFotovoltaica.objects.create(
        project=projeto, quantidade_modulos=10, fabricante='JA', modelo='625W'
    )
    s_temp = StringFotovoltaica.objects.create(
        project=projeto, quantidade_modulos=6, fabricante='JA', modelo='625W'
    )

    api = APIClient()

    # Dono pode editar e excluir enquanto em ANALISE_DE_DOCUMENTOS
    api.force_authenticate(user=dono)
    assert api.patch(
        f'/api/v1/projects/{projeto.pk}/strings/{s_temp.pk}/',
        {'quantidade_modulos': 7},
        format='json',
    ).status_code == 200
    assert api.delete(
        f'/api/v1/projects/{projeto.pk}/strings/{s_temp.pk}/'
    ).status_code == 204

    # Cliente alheio recebe 404
    api.force_authenticate(user=outro)
    assert api.get(f'/api/v1/projects/{projeto.pk}/strings/').status_code == 404

    # Após avançar, dono perde escrita (403)
    ClientProject.objects.filter(pk=projeto.pk).update(status=AndamentoDoProjeto.EXECUCAO.value)
    api.force_authenticate(user=dono)
    assert api.post(
        f'/api/v1/projects/{projeto.pk}/strings/',
        {'quantidade_modulos': 5, 'fabricante': 'JA', 'modelo': '550W'},
        format='json',
    ).status_code == 403

    # Técnico escreve (201), mas não exclui (403)
    api.force_authenticate(user=tecnico)
    resp_tec = api.post(
        f'/api/v1/projects/{projeto.pk}/strings/',
        {'quantidade_modulos': 5, 'fabricante': 'JA', 'modelo': '550W'},
        format='json',
    )
    assert resp_tec.status_code == 201
    s2_id = resp_tec.data['id']
    assert api.delete(f'/api/v1/projects/{projeto.pk}/strings/{s2_id}/').status_code == 403

    # Admin exclui s2 (204), mas recebe 409 na última string de projeto exigente avançado
    api.force_authenticate(user=admin)
    assert api.delete(f'/api/v1/projects/{projeto.pk}/strings/{s2_id}/').status_code == 204
    assert api.delete(f'/api/v1/projects/{projeto.pk}/strings/{s1.pk}/').status_code == 409


@pytest.mark.django_db
def test_promocao_coelba_para_energisa_preserva_strings():
    admin = _criar_usuario('admin_en@example.com', is_admin=True)
    dono = _criar_usuario('dono_en@example.com')
    projeto = _criar_projeto(dono, 'CLI-EN-PROMO', grupo='coelba')
    StringFotovoltaica.objects.create(
        project=projeto, quantidade_modulos=12, fabricante='JA', modelo='625W'
    )

    api = APIClient()
    api.force_authenticate(user=admin)
    resp = api.patch(
        f'/api/v1/projects/{projeto.pk}/',
        {
            'grupo': 'energisa',
            'cabo_mm2': 10.0,
            'isolacao_volts': 750,
            'cabos_por_fase': 1,
            'disjuntor_amperes': 40.0,
            'tipo_ramal': 'aereo',
        },
        format='json',
    )
    assert resp.status_code == 200
    energisa = EnergisaProject.objects.get(pk=projeto.pk)
    assert energisa.strings.count() == 1


@pytest.mark.django_db
def test_listagem_projetos_sem_n_mais_1_de_strings():
    admin = _criar_usuario('admin_nq@example.com', is_admin=True)
    dono = _criar_usuario('dono_nq@example.com')
    for i in range(5):
        p = _criar_projeto(dono, f'CLI-NQ-{i}', exige_strings=True)
        StringFotovoltaica.objects.create(
            project=p, quantidade_modulos=8, fabricante='JA', modelo='625W'
        )

    api = APIClient()
    api.force_authenticate(user=admin)

    with CaptureQueriesContext(connection) as ctx:
        resp = api.get('/api/v1/projects/')

    assert resp.status_code == 200
    queries_strings = [
        q['sql'] for q in ctx.captured_queries if 'documents_stringfotovoltaica' in q['sql']
    ]
    assert len(queries_strings) <= 1