from django.db import models
from django.core.validators import RegexValidator, FileExtensionValidator
from django.core.exceptions import ValidationError
from decimal import Decimal
import os
from django.utils import timezone

from solar.files.models import BaseModel, ArquivoMixin

from .utils import (
    CELULAR_REGEX, VOLTAGEM_CHOICES, DOCUMENT_TYPE_CHOICES_PESSOA,
    DOCUMENT_TYPE_CHOICES, IN_ANALYSIS, WATS_CHOICES,
    APPROVED, REJECTED, get_document_upload_path,
    validate_file_size, validate_file_extension, CONCESSIONARIA_CHOICES
)

# Modelos de opções
class AndamentoDoProjeto(models.TextChoices):
    ANALISE_DE_DOCUMENTOS = 'Em análise de documentos'
    EXECUCAO = "Projeto em Execução"
    PAGAMENTO_TRT_ART = 'Pagamento da TRT/ART'
    ANALISE_TECNICA = 'Projeto em análise técnica'
    APROVADO = 'Projeto aprovado'
    REPROVADO = 'Projeto reprovado'
    VISTORIA = 'Projeto em vistoria'
    CONCLUIDO = 'Projeto finalizado'

    @classmethod
    def get_display_name(cls, code):
           for status in cls:
               if status.name == code:
                   return status.value
           return None

class FaseInversor(models.TextChoices):
    MONOFASICO = 'monofasico', 'Monofásico'
    BIFASICO = 'bifasico', 'Bifásico'
    TRIFASICO = 'trifasico', 'Trifásico'

# Modelos fixos
class ClientProject(models.Model):
    codigoCliente = models.CharField(max_length=50, verbose_name="Código único do cliente")
    created_by = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='created_projects', verbose_name='Criado por'
    )
    nomeTitular = models.CharField(max_length=200, verbose_name="Nome do titular do projeto")
    classe = models.CharField(max_length=100, verbose_name="Classe")
    tipoDocumento = models.CharField(
        max_length=2, choices=DOCUMENT_TYPE_CHOICES_PESSOA, default='PJ', verbose_name="Tipo de cliente"
    )
    documento = models.CharField(
        max_length=18, verbose_name='Documento do Cliente (CPF/CNPJ)', null=True, blank=True
    )
    voltagem = models.CharField(max_length=100, choices=VOLTAGEM_CHOICES, help_text="Voltagem do consumidor")
    email = models.EmailField(max_length=255, unique=False, verbose_name='Email')
    telefone = models.CharField(
        max_length=11, validators=[RegexValidator(regex=CELULAR_REGEX, message='Celular inválido')], verbose_name='Telefone'
    )
    cep = models.CharField(
        max_length=9, validators=[RegexValidator(regex=r'^\d{5}-?\d{3}$', message="CEP deve estar no formato XXXXX-XXX")], verbose_name="CEP"
    )
    rua = models.CharField(max_length=200, verbose_name="Logradouro")
    numero = models.CharField(max_length=20, verbose_name="Número")
    bairro = models.CharField(max_length=100, verbose_name="Bairro")
    cidade = models.CharField(max_length=100, verbose_name="Cidade")
    complemento = models.CharField(max_length=200, blank=True, null=True, verbose_name="complementoo")

    # 🟢 Alterado para DecimalField para aceitar decimais
    latGraus = models.SmallIntegerField(verbose_name="Latitude (Graus)", help_text="Parte inteira da latitude (-90 a 90)", null=True, blank=True)
    latMin = models.SmallIntegerField(verbose_name="Latitude (Minutos)", help_text="Minutos da latitude (0 a 59)", null=True, blank=True)
    latSeg = models.FloatField(verbose_name="Latitude (Segundos)", help_text="Segundos da latitude (aceita decimais)", null=True, blank=True)
    
    longGraus = models.SmallIntegerField(verbose_name="Longitude (Graus)", help_text="Parte inteira da longitude (-180 a 180)", null=True, blank=True)
    longMin = models.SmallIntegerField(verbose_name="Longitude (Minutos)", help_text="Minutos da longitude (0 a 59)", null=True, blank=True)
    longSeg = models.FloatField(verbose_name="Longitude (Segundos)", help_text="Segundos da longitude (aceita decimais)", null=True, blank=True)

    
    documetacaoCompleta = models.BooleanField(default=False, verbose_name="Documentação completa")
    status = models.CharField(
           max_length=43, choices=AndamentoDoProjeto.choices, default=AndamentoDoProjeto.ANALISE_DE_DOCUMENTOS, verbose_name="Status do Projeto"
    )
    pedido_vistoria=models.BooleanField(default=False, verbose_name='Pedido de Vistoria Ativo?')
    vistoria_automatica = models.BooleanField(default=False, verbose_name="Vistoria Automática")
    observacoes = models.TextField(blank=True, null=True, verbose_name="Observações")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    grupo = models.CharField(
        max_length=20,
        choices=CONCESSIONARIA_CHOICES,
        blank=True,
        null=True,
        verbose_name='Grupo (Concessionária)'
    )

    @property
    def cnpj_or_cpf_do_cliente(self):
        if self.created_by:
            return self.created_by.cnpj_or_cpf_do_cliente
        return None

    @property
    def documento_tipo(self):
        return 'CPF' if self.tipoDocumento == 'PF' else 'PJ'

    @property
    def documento_label(self):
        return f"{self.documento_tipo}: {self.documento}" if self.documento else self.documento_tipo

    @property
    def decimal_latitude(self):
        if self.latGraus is None:
            return None
        lat_graus = float(self.latGraus)
        lat_min = self.latMin or 0
        lat_seg = self.latSeg or 0
        if lat_min == 0 and lat_seg == 0:
            return Decimal(str(self.latGraus)).quantize(Decimal('0.00000001'))
        sign = -1 if lat_graus < 0 else 1
        return Decimal(sign * (abs(lat_graus) + (lat_min / 60) + (lat_seg / 3600))).quantize(Decimal('0.00000001'))

    @property
    def decimal_longitude(self):
        if self.longGraus is None:
            return None
        long_graus = float(self.longGraus)
        long_min = self.longMin or 0
        long_seg = self.longSeg or 0
        if long_min == 0 and long_seg == 0:
            return Decimal(str(self.longGraus)).quantize(Decimal('0.00000001'))
        sign = -1 if long_graus < 0 else 1
        return Decimal(sign * (abs(long_graus) + (long_min / 60) + (long_seg / 3600))).quantize(Decimal('0.00000001'))

    @property
    def approved_documents_count(self):
        return self.documents.filter(status=ProjectDocument.STATUS_APPROVED).count()

    @property
    def in_analysis_documents_count(self):
        return self.documents.filter(status=ProjectDocument.STATUS_IN_ANALYSIS).count()

    @property
    def rejected_documents_count(self):
        return self.documents.filter(status=ProjectDocument.STATUS_REJECTED).count()

    @property
    def total_documents_count(self):
        return self.documents.count()

    @property
    def created_by_name(self):
        return self.created_by.name if self.created_by else "Usuário não identificado"

    @property
    def created_by_uuid(self):
        return str(self.created_by.uuid) if self.created_by else None

    def clean(self):
        super().clean()
        errors = {}

        if self.latGraus is not None and not (-90 <= self.latGraus <= 90):
            errors['latGraus'] = 'Entre -90 e 90.'
        if self.latMin is not None and not (0 <= self.latMin <= 59):
            errors['latMin'] = 'Entre 0 e 59.'
        if self.latSeg is not None and not (0 <= self.latSeg < 60):
            errors['latSeg'] = 'Deve ser maior ou igual a 0 e menor que 60.'

        if self.longGraus is not None and not (-180 <= self.longGraus <= 180):
            errors['longGraus'] = 'Entre -180 e 180.'
        if self.longMin is not None and not (0 <= self.longMin <= 59):
            errors['longMin'] = 'Entre 0 e 59.'
        if self.longSeg is not None and not (0 <= self.longSeg < 60):
            errors['longSeg'] = 'Deve ser maior ou igual a 0 e menor que 60.'

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            updated = set(update_fields)
            exclude = [
                f.name
                for f in self._meta.concrete_fields
                if f.name not in updated and f.attname not in updated
            ]
            self.full_clean(exclude=exclude)
        else:
            self.full_clean()
        super().save(*args, **kwargs)

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Projeto do Cliente"
        verbose_name_plural = "Projetos dos Clientes"

    def _normalize_text_fields(self):
        if self.nomeTitular:
            self.nomeTitular = self.nomeTitular.upper()
        if self.documento:
            self.documento = ''.join(filter(str.isdigit, self.documento))
        if self.telefone:
            self.telefone = ''.join(filter(str.isdigit, self.telefone))

    def get_required_documents(self):
        return [
            'documento_cliente',
            'unidade_geradora_fatura',
            'unidades_consumidoras_fatura',
            'lista_material',
            'procuracao_assinada',
            'cartao_cnpj',
            'inscricao_estadual',
            'contrato_social',
            'pagamento_art',
            'pagamento_trt',
        ]

    def check_documetacaoCompleta(self):
        required_docs = self.get_required_documents()
        uploaded_approved_doc_types = set(
            self.documents.filter(status=ProjectDocument.STATUS_APPROVED).values_list('document_type', flat=True)
        )
        self.documetacaoCompleta = all(doc_type in uploaded_approved_doc_types for doc_type in required_docs)
        self.save(update_fields=['documetacaoCompleta'])

    def __str__(self):
        return f"{self.codigoCliente} - {self.nomeTitular} (Criado por: {self.created_by_name})"

class ProjectStatusHistory(models.Model):
    project = models.ForeignKey(
        ClientProject, 
        on_delete=models.CASCADE, 
        related_name='status_history'
    )
    changed_by_uuid = models.CharField(max_length=255, verbose_name="UUID do Usuário", null=True, blank=True)
    old_status = models.CharField(max_length=100, verbose_name="Status Antigo")
    new_status = models.CharField(max_length=100, verbose_name="Status Novo")
    changed_at = models.DateTimeField(auto_now_add=True, verbose_name="Data e Hora da Mudança")

    class Meta:
        ordering = ['-changed_at'] # Traz os mais recentes primeiro
        verbose_name = "Histórico de Status"
        verbose_name_plural = "Históricos de Status"

    def __str__(self):
        return f"Projeto {self.project.codigoCliente}: {self.old_status} -> {self.new_status}"
    
class ConsumerUnit(models.Model):
    project = models.ForeignKey(
        ClientProject, 
        on_delete=models.CASCADE, 
        related_name='consumer_units',
        null=True,   # Mude o default=0 para null=True
        blank=True
    )
    codigoCliente = models.CharField(max_length=50, verbose_name="Código único do cliente")
    porcentagem = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True, verbose_name="Porcentagem (%)")
    priority_level = models.PositiveSmallIntegerField(
        verbose_name="Nível de Prioridade", help_text="Um valor inteiro...", null=True, blank=True
    )
    prioridade_is_porcentagem = models.BooleanField(
        default= True, verbose_name="Prioridade baseada em porcentagem", help_text="Se marcado..."
    )

    class Meta:
        verbose_name = "Unidade Consumidora"
        verbose_name_plural = "Unidades Consumidoras"
        ordering = ['priority_level']

    def clean(self):
        super().clean()
        if self.project and self.priority_level is not None:
            all_units_for_project = ConsumerUnit.objects.filter(project=self.project)
            if self.pk:
                all_units_for_project = all_units_for_project.exclude(pk=self.pk)
            current_count_excluding_self = all_units_for_project.count()
            max_allowed_priority = current_count_excluding_self
            if not self.pk:
                max_allowed_priority += 1
            else:
                max_allowed_priority = ConsumerUnit.objects.filter(project=self.project).count()
            if not (1 <= self.priority_level <= max_allowed_priority):
                raise ValidationError({'priority_level': f"O nível de prioridade deve ser entre 1 e {max_allowed_priority} para este projeto."})

        # Validacao consertada
        if self.prioridade_is_porcentagem:
            self.priority_level = None
        else:
            self.porcentagem = None

    def __str__(self):
        return f"UC {self.codigoCliente} - Projeto: {self.project.codigoCliente} (Prioridade: {self.priority_level})"

class ListaDeMateriais(models.Model):
    project = models.ForeignKey(ClientProject, on_delete=models.CASCADE, related_name='material_lists', null=True, blank=True)
    tipo = models.CharField(verbose_name="Tipo do Inversor ou Módulo", max_length=50, blank=True, null=True)
    marca = models.CharField(verbose_name="Marca dos Módulos Fotovoltaicos", max_length=100, blank=True, null=True)
    quantidade = models.PositiveIntegerField(verbose_name="Número de módulos", blank=True, null=True)
    modelo = models.CharField(max_length=100, verbose_name="Modelo dos módulos", blank=True, null=True)
    potencia = models.DecimalField(
        max_digits=20, decimal_places=10, verbose_name="Potência de cada Módulo Fotovoltaico (W)", blank=True, null=True
    )
    unidade_de_medida = models.CharField(
        max_length=100, choices=WATS_CHOICES, help_text="Unidade de medida", default="wats"
    )
    # 🟢 NOVOS CAMPOS OPCIONAIS (Tipo Float)
    tensao_nominal = models.CharField(verbose_name="Tensão Nominal (V)", max_length=10, blank=True, null=True)
    disjuntor = models.FloatField(verbose_name="Disjuntor (A)", blank=True, null=True)
    
class ProjectProtocol(models.Model):
    project = models.ForeignKey(
        ClientProject, 
        on_delete=models.CASCADE, 
        related_name='protocolos',
        verbose_name="Projeto"
    )
    numero_protocolo = models.CharField(
        max_length=100, 
        verbose_name="Número do Protocolo", 
        null=True, 
        blank=True
    )
    data_limite = models.DateField(
        verbose_name="Data Limite", 
        null=True, 
        blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Data de Criação")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Última Atualização")

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Protocolo do Projeto"
        verbose_name_plural = "Protocolos dos Projetos"

    def __str__(self):
        protocolo_str = self.numero_protocolo if self.numero_protocolo else "Sem protocolo"
        return f"Protocolo {protocolo_str} - Projeto {self.project.codigoCliente}"

class AbstractDocument(BaseModel, ArquivoMixin):
    STATUS_CHOICES = [
        ('IN_ANALYSIS', 'Em Análise'),
        ('APPROVED', 'Aprovado'),
        ('REJECTED', 'Rejeitado'),
    ]
    STATUS_IN_ANALYSIS = 'IN_ANALYSIS'
    STATUS_APPROVED = 'APPROVED'
    STATUS_REJECTED = 'REJECTED'

    # Campos comuns a todos os documentos

    document_name = models.CharField(max_length=80, verbose_name="Nome opcional", blank=True, null=True)
    # A choice list para `document_type` será gerida de forma diferente se os serviços precisarem de opções diferentes
    document_type = models.CharField(max_length=80, verbose_name="Tipo do documento") 
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_IN_ANALYSIS, verbose_name="Status")
    rejection_reason = models.TextField(blank=True, null=True, verbose_name="Motivo da rejeição")
    approved_at = models.DateTimeField(blank=True, null=True, verbose_name="Data de Aprovação")

    related_payment_document = models.ForeignKey(
        'self', 
        on_delete=models.SET_NULL, # Ou models.CASCADE
        null=True, 
        blank=True, 
        related_name='%(class)s_payment_proofs', # 👈 O %(class)s previne conflitos de herança
        help_text="Boleto relacionado"
    )

    class Meta:
        abstract = True
        ordering = ['-created_at']

    def clean(self):
        super().clean()
        if self.arquivo:
            try:
                validate_file_size(self.arquivo)
            except ValidationError as e:
                raise ValidationError({'arquivo': e.message})

    def delete(self, *args, **kwargs):
        arquivo_path = self.arquivo.path if self.arquivo else None
        arquivo_storage = self.arquivo.storage if self.arquivo else None
        super().delete(*args, **kwargs)

        if arquivo_path:
            try:
                if os.path.isfile(arquivo_path):
                    os.remove(arquivo_path)
                elif arquivo_storage:
                    arquivo_storage.delete(arquivo_path)
            except Exception as e:
                pass

    @property
    def is_payment_complete(self):
        if self.document_type == 'boleto':
            return self.payment_proofs.filter(status=self.STATUS_APPROVED).exists()
        elif self.document_type == 'comprovante_de_pagamento':
            return self.status == self.STATUS_APPROVED and self.related_payment_document is not None
        return False

    @property
    def payment_status(self):
        if self.document_type == 'boleto':
            if self.payment_proofs.filter(status=self.STATUS_APPROVED).exists():
                return 'PAGO'
            elif self.payment_proofs.exists():
                return 'COMPROVANTE_EM_ANALISE'
            else:
                return 'PENDENTE'
        return None

    @property
    def is_payment_document(self):
        return self.document_type in ['boleto', 'comprovante_de_pagamento']

    @property
    def days_since_upload(self):
        if self.created_at:
            delta = timezone.now() - self.created_at
            return delta.days
        return 0

    @property
    def is_recent(self):
        return self.days_since_upload <= 7


# 2. ADAPTAR A CLASSE PROJECTDOCUMENT PARA HERDAR DA CLASSE ABSTRATA
class ProjectDocument(AbstractDocument):
    project = models.ForeignKey(
        'ClientProject', 
        on_delete=models.CASCADE, 
        related_name='documents',
        null=True,   
        blank=True
    )

    class Meta(AbstractDocument.Meta):
        verbose_name = "Documento do Projeto"
        verbose_name_plural = "Documentos do Projeto"
        indexes = [
            models.Index(fields=['project', 'document_type']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"{self.document_type} - {self.project.codigoCliente if self.project else 'S/P'} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        try:
            if self.project:
                self.project.check_documetacaoCompleta()
        except Exception as e:
            pass

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)
        try:
            if self.project:
                self.project.check_documetacaoCompleta()
        except Exception as e:
            pass

class EnergisaProject(ClientProject):
    """
    Modelo para projetos da concessionária Energisa.
    Herda todos os campos de ClientProject.
    """
    TIPO_TENSAO_CHOICES = [
        ('individual', 'Individual'),
        ('coletivo', 'Coletivo'),
    ]
    
    ISOLACAO_CHOICES = [
        (750, '750 Volts'),
        (1000, '1000 Volts'),
    ]
    
    TIPO_RAMAL_CHOICES = [
        ('aereo', 'Aéreo'),
        ('subterraneo', 'Subterrâneo'),
    ]

    tensao_tipo = models.CharField('Tipo de Tensão', max_length=15, choices=TIPO_TENSAO_CHOICES, default='individual')
    tensao_imagem = models.ImageField(
        'Imagem da Tensão (Coletivo)', 
        upload_to='projetos/energisa/tensao/', 
        null=True, 
        blank=True,
        help_text='Opcional. Apenas aplicável se a tensão for Coletiva.'
    )
    
    cabo_mm2 = models.FloatField('Cabo (mm²)')
    isolacao_volts = models.IntegerField('Isolação do Cabo (V)', choices=ISOLACAO_CHOICES)
    cabos_por_fase = models.IntegerField('Cabos por Fase')
    disjuntor_amperes = models.FloatField('Disjuntor (A)')
    dps_ka = models.FloatField('Dispositivo de Proteção contra Surtos - DPS (Amperagem)', null=True, blank=True)
    dps_isolacao = models.FloatField('Isolação do DPS (V)', null=True, blank=True)
    tipo_ramal = models.CharField('Tipo de Ramal', max_length=15, choices=TIPO_RAMAL_CHOICES)

    class Meta:
        verbose_name = 'Projeto Energisa'
        verbose_name_plural = 'Projetos Energisa'

    def save(self, *args, **kwargs):
        # Garante que o projeto sempre pertença ao grupo Energisa
        # (Ajuste 'grupo' para o nome exato da variável que você usa em ClientProject para definir Coelba/Energisa)
        self.grupo = 'energisa'  
        
        # Regra de negócio: Limpa a imagem caso alguém mude de Coletivo para Individual
        if self.tensao_tipo == 'individual':
            self.tensao_imagem = None
            
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Energisa: {super().__str__()}"

# Tabelas de adaptação para modulos e inversores

class ProjetoModulo(BaseModel):

    project = models.ForeignKey(
        ClientProject,
        on_delete=models.CASCADE,
        related_name='modulos',
    )

    marca = models.CharField(max_length=100, blank=True, null=True)
    modelo = models.CharField(max_length=100, blank=True, null=True)
    quantidade = models.PositiveIntegerField(blank=True, null=True)
    potencia = models.DecimalField(
        max_digits=20,
        decimal_places=10,
        blank=True,
        null=True,
        verbose_name="Potência de cada módulo",
    )
    unidade_de_medida = models.CharField(
        max_length=100,
        choices=WATS_CHOICES,
        default="wats",
    )
    # Vínculo temporário para backfill idempotente e reconciliação; remover na fase Contract
    origem_material = models.OneToOneField(
        ListaDeMateriais,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='modulo_migrado',
    )

    class Meta:
        ordering = ['id']
        verbose_name = "Módulo do Projeto"
        verbose_name_plural = "Módulos dos Projetos"


class ProjetoInversor(BaseModel):
    project = models.ForeignKey(
        ClientProject,
        on_delete=models.CASCADE,
        related_name='inversores',
    )

    marca = models.CharField(max_length=100, blank=True, null=True)
    modelo = models.CharField(max_length=100, blank=True, null=True)
    quantidade = models.PositiveIntegerField(blank=True, null=True)
    potencia = models.DecimalField(
        max_digits=20,
        decimal_places=10,
        blank=True,
        null=True,
        verbose_name="Potência do inversor",
    )
    unidade_de_medida = models.CharField(
        max_length=100,
        choices=WATS_CHOICES,
        default="kw",
    )
    tensao_nominal = models.CharField(max_length=10, blank=True, null=True)
    disjuntor = models.FloatField(blank=True, null=True)
    fase = models.CharField(
        max_length=10,
        choices=FaseInversor.choices,
        blank=True,
        null=True,
        verbose_name="Fase do inversor",
    )
    # Vínculo temporário para backfill idempotente e reconciliação; remover na fase Contract
    origem_material = models.OneToOneField(
        ListaDeMateriais,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='inversor_migrado',
    )

    class Meta:
        ordering = ['id']
        verbose_name = "Inversor do Projeto"
        verbose_name_plural = "Inversores dos Projetos"