import logging
import os
from django.conf import settings
from django.utils import timezone
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from email.mime.image import MIMEImage

from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.db import transaction
from solar.notifications.models import Notification

logger = logging.getLogger(__name__)
User = get_user_model()

# ==============================================================================
# 🟢 CAMADA 1: CORE / BASE ABSOLUTA
# ==============================================================================
def _enviar_payload_websocket(group_name, title, message, url=""):
    channel_layer = get_channel_layer()
    if not channel_layer:
        return
        
    payload = {
        'type': 'send_notification',
        'data': {
            'title': title, 
            'message': message,
            'url': url,
            'timestamp': timezone.now().isoformat()
        }
    }
    try:
        async_to_sync(channel_layer.group_send)(group_name, payload)
    except Exception as e:
        logger.error(f"Erro ao enviar WebSocket: {str(e)}")

def _enviar_email_template(to_emails, subject, template_name, context):
    try:
        if isinstance(to_emails, str):
            to_emails = [to_emails]
            
        html_content = render_to_string(template_name, context)
        text_content = strip_tags(html_content)

        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=to_emails
        )
        msg.attach_alternative(html_content, "text/html")
        msg.send(fail_silently=False)
        logger.info(f"E-mail enviado com sucesso para {to_emails}")
        return True
    except Exception as e:
        logger.error(f"Falha crítica no disparo de e-mail: {str(e)}")
        return False


# ==============================================================================
# 🟡 CAMADA 2: ROTEAMENTO E TRANSAÇÃO
# ==============================================================================
def _rotear_e_salvar_notificacao(projeto=None, service=None, sender=None, publico_alvo=None, title='', message='', category='', url="", cliente=None, email_data=None):
    destinatarios = []
    group_names = []
    emails_destino = []
    
    if publico_alvo == 'cliente':
        usuario_alvo = cliente or (projeto.created_by if projeto else (service.solicitante if service else None))
        if usuario_alvo:
            destinatarios = [usuario_alvo]
            emails_destino = [usuario_alvo.email] if usuario_alvo.email else []
            group_names = [f'user_notifications_{usuario_alvo.pk}']
            
    elif publico_alvo == 'admins':
        destinatarios = list(User.objects.filter(is_admin=True, is_active=True))
        emails_destino = [a.email for a in destinatarios if a.email]
        group_names = [f'user_notifications_{a.pk}' for a in destinatarios]
        
    elif publico_alvo == 'externos_tipo':
        if service and service.tipo:
            destinatarios = list(User.objects.filter(is_externo=True, tipos_servico=service.tipo).distinct())
            group_names = [f'user_notifications_{u.pk}' for u in destinatarios]
            
            # CORREÇÃO: Extrai os e-mails válidos dos destinatários externos
            emails_destino = [u.email for u in destinatarios if getattr(u, 'email', None)]

    elif publico_alvo == 'envolvidos_servico':
        if service:
            externos = list(User.objects.filter(is_externo=True, tipos_servico=service.tipo).distinct())
            solicitante = [service.solicitante] if service.solicitante else []
            destinatarios = list(set(externos + solicitante))
            group_names = [f'user_notifications_{u.pk}' for u in destinatarios]
            
            # CORREÇÃO: Extrai os e-mails válidos de todos os envolvidos (externos + cliente)
            emails_destino = [u.email for u in destinatarios if getattr(u, 'email', None)]
            
    # CORREÇÃO P1-10 e R2: Novo grupo para incluir administradores nos avisos de anexos da equipe
    elif publico_alvo == 'equipe_e_externos':
        if service:
            externos = list(User.objects.filter(is_externo=True, tipos_servico=service.tipo).distinct())
            admins = list(User.objects.filter(is_admin=True))
            destinatarios = list(set(externos + admins))
            emails_destino = [u.email for u in destinatarios if getattr(u, 'email', None)]
            group_names = [f'user_notifications_{u.pk}' for u in destinatarios]
    else:
        logger.error(f"Público alvo '{publico_alvo}' desconhecido.")
        return

    if not destinatarios:
        return

    try:
        # PASSO A: Preparar a lista de notificações
        notificacoes_para_criar = [
            Notification(
                project=projeto,
                service=service,
                sender=sender,
                recipient=user,
                title=title,
                message=message,
                category=category
            )
            for user in destinatarios if user
        ]

        # Inicia a transação com o banco de dados
        with transaction.atomic():
            # Grava no banco de dados primeiro
            Notification.objects.bulk_create(notificacoes_para_criar)

            # Define o que vai acontecer DEPOIS que o banco salvar
            def disparar_alertas():
                # PASSO B: Disparar E-mail (agora não cancela o banco se falhar)
                if email_data and emails_destino:
                    _enviar_email_template(
                        to_emails=emails_destino,
                        subject=email_data['subject'],
                        template_name=email_data['template'],
                        context=email_data['context']
                    )

                # PASSO C: Disparar WebSocket
                for g_name in set(group_names):
                    _enviar_payload_websocket(g_name, title, message, url)

            # Diz ao Django para rodar a função "disparar_alertas" apenas quando o commit acabar
            transaction.on_commit(disparar_alertas)
        
        logger.info(f"Notificação '{category}' registrada com sucesso para {publico_alvo}.")

    except Exception as e:
        logger.error(f"Notificação abortada no banco de dados. Motivo: {str(e)}")


# ==============================================================================
# 🟠 CAMADA 3: CENTRAL DE REGRAS 
# ==============================================================================
# ==============================================================================
def _construir_mensagem_notificacao(projeto=None, service=None, evento=None, context=None, sender=None):
    context = context or {}
    title = ""
    message = ""
    category = ""
    publico_alvo = ""
    url = ""
    email_data = None
    
    cliente_direto = context.get('cliente')

    # CORREÇÃO R2: Estratégia de "Alias" - Injetamos os nomes originais E os novos
    # dentro do context enviado para o _enviar_email_template, sem alterar a assinatura base
    context_alias = {
        'service': service,
        'servico': service, # Variável usada pelos novos templates de Serviço
        'nome_documento': context.get('nome_documento', ''),
        'nome_doc': context.get('nome_documento', ''), # Variável usada pelos novos templates de Serviço
        'titulo': context.get('titulo', ''),
        'motivo': context.get('motivo', ''),
        'prazo': service.tipo.prazo_informativo if (service and service.tipo) else "1 dia útil",
    }

    # --------------------------------------------------------------------------
    # EVENTOS DO MÓDULO DE SERVIÇOS
    # --------------------------------------------------------------------------
    if evento == 'servico_criado':
        publico_alvo = 'externos_tipo'
        category = "SERVICO_NOVO"
        title = "Nova Solicitação de Serviço"
        nome_tipo = service.tipo.nome if (service and service.tipo) else "Serviço"
        
        message = f"Nova solicitação #{service.id} de {nome_tipo} criada. Prazo informado: {context_alias['prazo']}."
        url = f"/servicos/{service.pk}/"
        

        context_atualizado = dict(context_alias)
        context_atualizado['mensagem'] = message 

        email_data = {
            'subject': f"[SERVIÇO] Nova Solicitação #{service.id} - {nome_tipo}",
            'template': 'email/services/nova_solicitacao.html',
            'context': context_atualizado # <--- Usar o contexto atualizado
        }

    elif evento == 'usuario_externo_criado':
        publico_alvo = 'cliente' 
        category = "ACESSO_LIBERADO"
        title = "Acesso de Parceiro Liberado"
        message = "O seu perfil de Parceiro Executor foi criado e o acesso está liberado."
        url = "/servicos/"
        
        frontend_url = getattr(settings, 'FRONTEND_URL', 'https://www.sntecsolar.com.br/login')
        
        email_data = {
            'subject': "Bem-vindo à equipe parceira da SN Solar Tech!",
            'template': 'email/admin/novo_usuario_externo.html',
            'context': {
                'nome_usuario': cliente_direto.get_short_name() if cliente_direto else "Parceiro",
                'email': cliente_direto.email if cliente_direto else "",
                'senha_provisoria': context.get('senha_provisoria'),
                'servicos_habilitados': cliente_direto.tipos_servico.all() if cliente_direto else [],
                'url_painel': f"{frontend_url}/login/"
            }
        }

    elif evento == 'servico_status_alterado':
        publico_alvo = 'envolvidos_servico'
        category = "SERVICO_STATUS"
        title = "Status do Serviço Atualizado"
        status_disp = service.get_status_display() if hasattr(service, 'get_status_display') else service.status
        
        message = f"A solicitação de serviço #{service.id} mudou para o status: {status_disp}."
        url = f"/servicos/{service.pk}/"
        

        context_atualizado = dict(context_alias)
        context_atualizado['mensagem'] = message

        email_data = {
            'subject': f"Atualização no Serviço #{service.id}",
            'template': 'email/services/status_alterado.html',
            'context': context_atualizado # <--- Usar o contexto atualizado
        }

    elif evento == 'servico_pendencia':
        publico_alvo = 'externos_tipo' if (sender and sender == service.solicitante) else 'cliente'
        category = "SERVICO_PENDENCIA"
        title = "Pendência na Solicitação"
        
        message = f"Pendência na solicitação #{service.id}: {context_alias['titulo']}"
        url = f"/servicos/{service.pk}/"
        email_data = {
            'subject': f"Pendência na Solicitação #{service.id}",
            'template': 'email/services/pendencia.html', # CORREÇÃO R2: Ficheiro renomeado de pedencia.html para pendencia.html
            'context': context_alias
        }

    elif evento == 'servico_documento_rejeitado':
        publico_alvo = 'cliente'
        category = "SERVICO_DOCUMENTO_RECUSADO"
        title = "Anexo de Serviço Recusado"
        
        message = f"O anexo '{context_alias['nome_doc']}' na solicitação #{service.id} foi recusado. Motivo: {context_alias['motivo']}"
        url = f"/servicos/{service.pk}/"
        email_data = {
            'subject': f"Anexo Recusado - Solicitação #{service.id}",
            'template': 'email/services/documento_rejeitado.html',
            'context': context_alias
        }

    elif evento == 'servico_boleto_adicionado':
        publico_alvo = 'cliente'
        category = "SERVICO_BOLETO_ADICIONADO"
        title = "Novo Boleto Disponível"
        message = f"Um novo boleto foi anexado à sua solicitação de serviço #{service.id}."
        url = f"/servicos/{service.pk}/"
        email_data = {
            'subject': f"Boleto Disponível - Solicitação #{service.id}",
            'template': 'email/services/boleto_disponivel.html',
            'context': context_alias
        }

    elif evento == 'servico_comprovante_adicionado':
        publico_alvo = 'equipe_e_externos' # CORREÇÃO P1-10: Notifica externos e administradores
        category = "SERVICO_COMPROVANTE_ENVIADO"
        title = "Comprovante de Serviço Recebido"
        message = f"O cliente enviou um comprovante de pagamento para a solicitação de serviço #{service.id}."
        url = f"/servicos/{service.pk}/"
        email_data = {
            'subject': f"[FINANCEIRO] Comprovante Recebido - Serviço #{service.id}",
            'template': 'email/services/comprovante_recebido.html',
            'context': context_alias
        }

    # CORREÇÃO R2: Evento 'servico_documento_reenviado' incluído para não disparar log de erro
    elif evento == 'servico_documento_reenviado':
        publico_alvo = 'equipe_e_externos' # Vai apenas para a equipa, o cliente não precisa ser avisado que ele mesmo enviou
        category = "SERVICO_REENVIO"
        title = "Documento Reenviado"
        nome_doc = context.get('nome_documento', '')
        
        message = f"O cliente reenviou o documento '{nome_doc}' para análise na solicitação #{service.id}."
        url = f"/servicos/{service.pk}/"
        email_data = {
            'subject': f"Documento Reenviado - #{service.id}",
            'template': 'email/services/documento_reenviado.html',
            'context': {
                'service': service, 
                'servico': service, # Alias para os novos templates
                'nome_doc': nome_doc,
                'nome_documento': nome_doc
            }
        }
    # --------------------------------------------------------------------------
    # EVENTOS DE PROJETO
    # --------------------------------------------------------------------------
    elif evento == 'documento_rejeitado':
        publico_alvo = 'cliente'
        documento = context.get('documento')
        nome_doc = documento.get_document_type_display() if documento else "documento"
        motivo = documento.rejection_reason if (documento and documento.rejection_reason) else "Verifique as pendências no painel."
        
        category = "DOCUMENTO_RECUSADO"
        title = f"{nome_doc.title()} Recusado"
        message = f"Seu arquivo '{nome_doc}' do projeto {projeto.codigoCliente} não foi aceito. Motivo: {motivo}"
        email_data = {
            'subject': f"Pendência no seu Projeto Solar - {projeto.codigoCliente}",
            'template': 'email/client/documento_rejeitado.html',
            'context': {'projeto': projeto, 'nome_documento': nome_doc, 'motivo': motivo}
        }

    elif evento == 'documento_aprovado':
        publico_alvo = 'cliente'
        documento = context.get('documento')
        nome_doc = documento.get_document_type_display() if documento else "documento"
        
        category = "DOCUMENTO_APROVADO"
        title = f"{nome_doc.title()} Aprovado!"
        message = f"O seu arquivo '{nome_doc}' do projeto {projeto.codigoCliente} foi analisado e aprovado."
        email_data = {
            'subject': f"Documento Aprovado - Projeto {projeto.codigoCliente}",
            'template': 'email/client/documento_aprovado.html',
            'context': {'projeto': projeto, 'nome_documento': nome_doc}
        }
    
    elif evento == 'novo_projeto_criado':
        publico_alvo = 'admins'
        category = "NOVO_PROJETO"
        vistoria_label = "Sim" if projeto.vistoria_automatica else "Não"
        title = "Novo Projeto Adicionado"
        message = f"O projeto {projeto.codigoCliente} ({projeto.nomeTitular}) foi registado no sistema. Vistoria automática: {vistoria_label}."
        url = f"/admin/projetos/{projeto.pk}/"
        email_data = {
            'subject': f"[SISTEMA] Novo Projeto Registado - {projeto.codigoCliente}",
            'template': 'email/admin/novo_projeto.html',
            'context': {
                'projeto': projeto,
                'url_painel': url,
                'vistoria_automatica': vistoria_label,
            }
        }
        
    elif evento == 'boleto_adicionado':
        publico_alvo = 'cliente'
        category = "BOLETO_ADICIONADO"
        title = "Novo Boleto Disponível"
        message = f"Um novo boleto foi anexado ao seu projeto {projeto.codigoCliente}."
        email_data = {
            'subject': f"Seu boleto está disponível - Projeto {projeto.codigoCliente}",
            'template': 'email/client/boleto_disponivel.html',
            'context': {'projeto': projeto}
        }

    elif evento == 'status_projeto_alterado':
        publico_alvo = 'cliente'
        category = "STATUS_ALTERADO"
        title = "Status do Projeto Atualizado"
        message = f"O status do seu projeto {projeto.codigoCliente} mudou de '{context.get('status_antigo')}' para '{context.get('status_novo')}'."
        email_data = {
            'subject': f"Atualização de Status - Projeto {projeto.codigoCliente}",
            'template': 'email/client/status_alterado.html',
            'context': {'projeto': projeto, 'status_antigo': context.get('status_antigo'), 'status_novo': context.get('status_novo')}
        }
        
    elif evento == 'protocolo_atualizado':
        publico_alvo = 'admins'
        category = "PROTOCOLO_ATUALIZADO"
        title = f"Protocolo Atualizado - {projeto.codigoCliente}"
        
        data_limite_br = context.get('data_limite')
        if data_limite_br:
            if isinstance(data_limite_br, str) and '-' in data_limite_br:
                try:
                    ano, mes, dia = data_limite_br.split('-')
                    data_limite_br = f"{dia}/{mes}/{ano}"
                except ValueError:
                    pass
            elif hasattr(data_limite_br, 'strftime'):
                data_limite_br = data_limite_br.strftime('%d/%m/%Y')
        else:
            data_limite_br = "Não informada"

        numero_proto = context.get('numero_protocolo')
        message = f"O projeto {projeto.codigoCliente} recebeu: Protocolo {numero_proto}. Vencimento: {data_limite_br}."
        url = f"/admin/projetos/{projeto.pk}/"
        email_data = {
            'subject': f"[ALERTA TÉCNICO] Protocolo Inserido - {projeto.codigoCliente}",
            'template': 'email/admin/protocolo_atualizado.html',
            'context': {'projeto': projeto, 'numero_protocolo': numero_proto, 'data_limite': data_limite_br, 'url_painel': url}
        }

    elif evento == 'comprovante_adicionado':
        publico_alvo = 'admins'
        category = "COMPROVANTE_ENVIADO"
        title = "Novo Comprovante Recebido"
        message = f"O cliente {projeto.nomeTitular} enviou um comprovante de pagamento para o projeto {projeto.codigoCliente}."
        url = f"/admin/projetos/{projeto.pk}/"
        email_data = {
            'subject': f"[FINANCEIRO] Comprovante Recebido - {projeto.nomeTitular}",
            'template': 'email/admin/comprovante_recebido.html',
            'context': {'projeto': projeto, 'url_painel': url}
        }

    elif evento == 'vistoria_solicitada':
        publico_alvo = 'admins'
        category = "VISTORIA_SOLICITADA"
        title = "Solicitação de Vistoria"
        message = f"O usuário {sender.get_full_name() if sender else 'Cliente'} solicitou uma vistoria para o projeto {projeto.codigoCliente}."
        url = f"/admin/projetos/{projeto.pk}/"
        email_data = {
            'subject': f"[OPERACIONAL] Nova Vistoria Solicitada - {projeto.codigoCliente}",
            'template': 'email/admin/vistoria_solicitada.html',
            'context': {'projeto': projeto, 'url_painel': url}
        }

    elif evento == 'vistoria_automatica_agendada':
        publico_alvo = 'admins'
        category = "VISTORIA_AUTOMATICA"
        title = "Vistoria automática pendente"
        message = f"O projeto {projeto.codigoCliente} foi aprovado e o cliente optou por vistoria automática. Agende a vistoria."
        url = f"/admin/projetos/{projeto.pk}/"
        email_data = {
            'subject': f"[OPERACIONAL] Vistoria Automática Pendente - {projeto.codigoCliente}",
            'template': 'email/admin/vistoria_automatica.html',
            'context': {'projeto': projeto, 'url_painel': url}
        }
    
    # --------------------------------------------------------------------------
    # NOVOS EVENTOS: DOCUMENTOS DIRETOS DO USUÁRIO
    # --------------------------------------------------------------------------
    elif evento == 'user_boleto_adicionado':
        publico_alvo = 'cliente'
        category = "BOLETO_ADICIONADO"
        title = "Novo Boleto de Cadastro"
        message = "Um novo boleto de pagamento geral foi anexado ao seu perfil administrativo. Acesse para baixar."
        url = "/meus-documentos/"
        email_data = {
            'subject': "Novo Boleto Disponível na sua Conta",
            'template': 'email/client/user_boleto_disponivel.html',
            'context': {'cliente': cliente_direto}
        }

    elif evento == 'user_comprovante_adicionado':
        publico_alvo = 'admins'
        category = "COMPROVANTE_ENVIADO"
        nome_cliente = cliente_direto.get_full_name() if cliente_direto else "Um cliente"
        title = "Novo Comprovante de Usuário"
        message = f"O usuário {nome_cliente} enviou um comprovante de pagamento direto no perfil."
        url = f"/admin/usuarios/{cliente_direto.pk}/" if cliente_direto else ""
        email_data = {
            'subject': f"[FINANCEIRO] Comprovante Avulso Recebido - {nome_cliente}",
            'template': 'email/admin/user_comprovante_recebido.html',
            'context': {'cliente': cliente_direto, 'url_painel': url}
        }

    elif evento == 'documento_adicionado':
        publico_alvo = 'admins'
        category = "NOVO_DOCUMENTO"
        documento = context.get('documento')
        nome_doc = documento.get_document_type_display() if documento else "documento"
        nome_cliente = sender.get_full_name() if sender else (projeto.created_by.get_full_name() if projeto.created_by else "Um cliente")
        
        title = "Novo Documento Enviado"
        message = f"O cliente {nome_cliente} enviou o documento '{nome_doc}' para o projeto {projeto.codigoCliente}."
        url = f"/admin/projetos/{projeto.pk}/"
        email_data = {
            'subject': f"[SISTEMA] Novo Documento Recebido - {projeto.codigoCliente}",
            'template': 'email/admin/novo_documento.html',
            'context': {'projeto': projeto, 'nome_documento': nome_doc, 'url_painel': url}
        }
        
    else:
        logger.error(f"Evento desconhecido: {evento}")
        return

    _rotear_e_salvar_notificacao(
        projeto=projeto,
        service=service,
        sender=sender,
        publico_alvo=publico_alvo,
        title=title,
        message=message,
        category=category,
        url=url,
        cliente=cliente_direto,
        email_data=email_data
    )

# ==============================================================================
# 🔵 CAMADA 4: FUNÇÕES ESPECIALIZADAS (Strict Kwargs)
# ==============================================================================

# --- Destinadas ao Cliente ---
def notify_document_rejected(projeto, documento):
    _construir_mensagem_notificacao(projeto=projeto, evento='documento_rejeitado', context={'documento': documento})

def notify_document_approved(projeto, documento):
    _construir_mensagem_notificacao(projeto=projeto, evento='documento_aprovado', context={'documento': documento})

def notify_boleto_added(projeto, documento):
    _construir_mensagem_notificacao(projeto=projeto, evento='boleto_adicionado', context={'documento': documento})

def notify_project_status_changed(projeto, status_antigo, status_novo):
    _construir_mensagem_notificacao(projeto=projeto, evento='status_projeto_alterado', context={'status_antigo': status_antigo, 'status_novo': status_novo})

# Informar o usuário externo do acesso liberado e enviar senha provisória
def notificar_criacao_usuario_externo(usuario, senha_provisoria):
    """
    Notifica o parceiro externo recém-criado, enviando o e-mail com as credenciais.
    """
    _construir_mensagem_notificacao(
        evento='usuario_externo_criado', 
        context={'cliente': usuario, 'senha_provisoria': senha_provisoria}
    )

# --- Sem projeto atrelado, apenas user ---
def notify_user_boleto_added(cliente, documento):
    _construir_mensagem_notificacao(evento='user_boleto_adicionado', context={'cliente': cliente, 'documento': documento})

def notify_user_comprovante_added(cliente, documento, cliente_remetente):
    _construir_mensagem_notificacao(evento='user_comprovante_adicionado', context={'cliente': cliente, 'documento': documento}, sender=cliente_remetente)

# --- Destinadas aos Administradores ---
def notify_protocol_updated(projeto, numero_protocolo, data_limite):
    _construir_mensagem_notificacao(projeto=projeto, evento='protocolo_atualizado', context={'numero_protocolo': numero_protocolo, 'data_limite': data_limite})

def notify_new_project_created(projeto):
    _construir_mensagem_notificacao(projeto=projeto, evento='novo_projeto_criado')

def notify_comprovante_added(projeto, documento, cliente_remetente):
    _construir_mensagem_notificacao(projeto=projeto, evento='comprovante_adicionado', context={'documento': documento}, sender=cliente_remetente)

def notify_inspection_requested(projeto, usuario_solicitante):
    _construir_mensagem_notificacao(projeto=projeto, evento='vistoria_solicitada', sender=usuario_solicitante)

def notify_automatic_inspection(projeto):
    _construir_mensagem_notificacao(projeto=projeto, evento='vistoria_automatica_agendada')

def notify_client_document_uploaded(projeto, documento, cliente_remetente):
    _construir_mensagem_notificacao(projeto=projeto, evento='documento_adicionado', context={'documento': documento}, sender=cliente_remetente)

# --- SERVIÇOS ---
def notificar_nova_solicitacao(service):
    _construir_mensagem_notificacao(service=service, evento='servico_criado')

def notificar_mudanca_status(service):
    _construir_mensagem_notificacao(service=service, evento='servico_status_alterado')

def notificar_pendencia(service, titulo):
    _construir_mensagem_notificacao(service=service, evento='servico_pendencia', context={'titulo': titulo})

def notificar_documento_rejeitado_servico(service, nome_documento, motivo):
    _construir_mensagem_notificacao(service=service, evento='servico_documento_rejeitado', context={'nome_documento': nome_documento, 'motivo': motivo})

def notificar_boleto_anexado_servico(service):
    _construir_mensagem_notificacao(service=service, evento='servico_boleto_adicionado')

def notificar_comprovante_anexado_servico(service):
    _construir_mensagem_notificacao(service=service, evento='servico_comprovante_adicionado')

def notificar_documento_reenviado_servico(service, nome_documento):
    _construir_mensagem_notificacao(
        service=service, 
        evento='servico_documento_reenviado', 
        context={'nome_documento': nome_documento}
    )