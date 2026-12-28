import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APIClient

from solar.documents.models import ClientProject, ListaDeMateriais
from solar.documents.utils import VOLTAGEM_CHOICES

User = get_user_model()


def _criar_usuario(email, **extra):
    defaults = {'name': 'Usuario Teste'}
    defaults.update(extra)
    fields = {f.name for f in User._meta.concrete_fields}
    kwargs = {k: v for k, v in defaults.items() if k in fields}
    return User.objects.create_user(email=email, password='Password123!', **kwargs)


def _criar_projeto(owner, codigo='CLI-FASE-1'):
    return ClientProject.objects.create(
        codigoCliente=codigo,
        created_by=owner,
        nomeTitular='TITULAR TESTE',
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
        grupo='coelba',
    )


@pytest.mark.django_db
@override_settings(EXIGIR_FASE_INVERSOR=False)
def test_inversor_sem_fase_permitido_na_fase_1():
    user = _criar_usuario('cli_f1@example.com')
    projeto = _criar_projeto(user)
    api = APIClient()
    api.force_authenticate(user=user)

    resp = api.post(
        f'/api/v1/projects/{projeto.pk}/lista_materiais/',
        [{'tipo': 'Inversor', 'marca': 'GROWATT', 'modelo': '10K', 'quantidade': 1, 'potencia': '10'}],
        format='json',
    )
    assert resp.status_code == 201
    assert resp.data[0]['fase'] is None


@pytest.mark.django_db
@override_settings(EXIGIR_FASE_INVERSOR=True)
def test_inversor_sem_fase_ou_vazio_bloqueado_na_fase_3():
    user = _criar_usuario('cli_f3@example.com')
    projeto = _criar_projeto(user, 'CLI-FASE-3')
    api = APIClient()
    api.force_authenticate(user=user)

    for payload in [
        {'tipo': 'Inversor', 'marca': 'GROWATT', 'modelo': '10K', 'quantidade': 1, 'potencia': '10'},
        {'tipo': 'Inversor', 'marca': 'GROWATT', 'modelo': '10K', 'quantidade': 1, 'potencia': '10', 'fase': ''},
    ]:
        resp = api.post(
            f'/api/v1/projects/{projeto.pk}/lista_materiais/',
            payload,
            format='json',
        )
        assert resp.status_code == 400
        assert 'fase' in str(resp.data).lower()


@pytest.mark.django_db
@override_settings(EXIGIR_FASE_INVERSOR=True)
def test_modulo_com_fase_salvo_como_null_e_opcao_invalida_retorna_400():
    user = _criar_usuario('cli_mod@example.com')
    projeto = _criar_projeto(user, 'CLI-MOD-1')
    api = APIClient()
    api.force_authenticate(user=user)

    resp_mod = api.post(
        f'/api/v1/projects/{projeto.pk}/lista_materiais/',
        {'tipo': 'Modulo', 'marca': 'JA', 'modelo': '625W', 'quantidade': 10, 'potencia': '625', 'fase': 'monofasico'},
        format='json',
    )
    assert resp_mod.status_code == 201
    assert resp_mod.data['fase'] is None

    resp_bad = api.post(
        f'/api/v1/projects/{projeto.pk}/lista_materiais/',
        {'tipo': 'Inversor', 'marca': 'GROWATT', 'modelo': '10K', 'quantidade': 1, 'potencia': '10', 'fase': 'tetrafasico'},
        format='json',
    )
    assert resp_bad.status_code == 400


@pytest.mark.django_db
@override_settings(EXIGIR_FASE_INVERSOR=True)
def test_patch_legado_ok_e_troca_modulo_para_inversor_exige_fase():
    user = _criar_usuario('cli_leg@example.com')
    projeto = _criar_projeto(user, 'CLI-LEG-1')
    inversor_legado = ListaDeMateriais.objects.create(
        project=projeto,
        tipo='Inversor',
        marca='GROWATT',
        modelo='5K',
        quantidade=1,
        potencia='5',
        fase=None,
    )
    modulo = ListaDeMateriais.objects.create(
        project=projeto,
        tipo='Modulo',
        marca='JA',
        modelo='625W',
        quantidade=10,
        potencia='625',
        fase=None,
    )
    api = APIClient()
    api.force_authenticate(user=user)

    resp_leg = api.patch(
        f'/api/v1/projects/{projeto.pk}/lista_materiais/{inversor_legado.pk}/',
        {'quantidade': 2},
        format='json',
    )
    assert resp_leg.status_code == 200
    inversor_legado.refresh_from_db()
    assert inversor_legado.quantidade == 2
    assert inversor_legado.fase is None

    resp_troca = api.patch(
        f'/api/v1/projects/{projeto.pk}/lista_materiais/{modulo.pk}/',
        {'tipo': 'Inversor'},
        format='json',
    )
    assert resp_troca.status_code == 400
    assert 'fase' in str(resp_troca.data).lower()