"""Esquema de saída (as 57 colunas da tabela_completa) e modelos Pydantic
usados para validar tudo o que o modelo de IA devolve."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

# Ordem exata das colunas de public/data/sorfs.csv.
OUTPUT_COLUMNS: list[str] = [
    "chave", "artigo", "original_sequence", "original_orf_name", "original_orf_type",
    "orf_name", "orf_type", "orf_subtype", "Chr", "Start", "End", "Strand",
    "nt_transcript_length", "aa_orf_length", "nt_orf_sequence", "aa_orf_sequence",
    "transcript_id", "gene_id", "gene_name", "gene_biotype", "all_transcripts",
    "all_genes", "all_gene_names", "age", "disease_original", "disease",
    "disease_subtype", "tissue_or_cell", "evidence", "original_evidence", "DOI",
    "paper_link", "paper_title", "paper_citation", "source", "conservation",
    "signal_peptide", "Kozak", "functional_information", "start_codon",
    "simultaneous_expression", "rnacentral_id", "expression_group", "data_source",
    "transcript_name", "original_genome_version", "anotation_score",
    "original_orf_id", "transcript_biotype", "pif_hbp", "cif_hbp", "dropoff_hbp",
    "pif_ribocrypt", "cif_ribocrypt", "dropoff_ribocrypt", "orf_id",
    "associated_peptide_id",
]

# Campos que vêm de uma ORF individual (tabela suplementar ou texto).
ORF_FIELDS: list[str] = [
    "original_orf_id", "original_orf_name", "original_orf_type", "original_sequence",
    "Chr", "Start", "End", "Strand", "nt_orf_sequence", "aa_orf_sequence",
    "aa_orf_length", "nt_transcript_length", "transcript_id", "transcript_name",
    "transcript_biotype", "gene_id", "gene_name", "gene_biotype", "start_codon",
    "tissue_or_cell", "original_evidence", "conservation", "signal_peptide", "Kozak",
    "functional_information", "associated_peptide_id", "anotation_score",
    "pif_hbp", "cif_hbp", "dropoff_hbp", "pif_ribocrypt", "cif_ribocrypt",
    "dropoff_ribocrypt", "rnacentral_id", "expression_group", "age",
]

# Campos que, quando ausentes na ORF, herdam o valor do nível do artigo.
PAPER_DEFAULT_FIELDS: list[str] = [
    "DOI", "paper_link", "paper_title", "paper_citation", "original_genome_version",
    "data_source", "original_evidence", "tissue_or_cell",
]

# Campo "virtual" aceito no mapeamento de colunas: uma coluna com a coordenada
# inteira (ex.: "Chr1:1000-1200(+)") que o código separa em Chr/Start/End/Strand.
COORD_STRING = "coord_string"

# Campos "virtuais" de suporte por linha: uma coluna que diz se AQUELA ORF tem
# Ribo-seq / MS (ex.: "# unique peptides" > 0). Viram evidência só da linha.
SUPPORT_FIELDS = {"ribo_support": "Ribo-seq", "ms_support": "MS"}

NA = "NA"


class Evidence(BaseModel):
    """Trecho copiado literalmente do artigo que sustenta um valor."""

    field: str = Field(description="Nome do campo do esquema que este trecho sustenta")
    quote: str = Field(description="Trecho copiado palavra por palavra do texto do artigo")
    page: Optional[int] = Field(default=None, description="Página do PDF, se souber")


class PaperMetadata(BaseModel):
    """Dados no nível do artigo, que valem para todas as ORFs dele."""

    DOI: Optional[str] = None
    paper_title: Optional[str] = None
    paper_citation: Optional[str] = Field(
        default=None, description="Autor(es) (ano). Título. Revista volume:páginas."
    )
    species: Optional[str] = Field(default=None, description="Nome científico da espécie")
    original_genome_version: Optional[str] = Field(
        default=None, description="Assembly/anotação exatamente como o artigo escreve"
    )
    original_evidence: Optional[str] = Field(
        default=None,
        description="Métodos de evidência como o artigo descreve (Ribo-seq, MS, ensaio funcional...)",
    )
    evidence_methods: list[str] = Field(
        default_factory=list,
        description="Lista curta de métodos usados: ex. ['Ribo-seq','MS','functional assay','computational']",
    )
    tissue_or_cell: Optional[str] = None
    data_source: Optional[str] = Field(
        default=None, description="Códigos de acesso (GEO, SRA, PRIDE, MassIVE...) separados por ';'"
    )
    is_mipep_study: Optional[bool] = Field(
        default=None, description="True se o artigo trata de peptídeos codificados em pri-miRNA (miPEPs)"
    )
    notes: Optional[str] = None
    evidence: list[Evidence] = Field(default_factory=list)


class TextOrf(BaseModel):
    """ORF descrita explicitamente no texto (comum em artigos de miPEP)."""

    original_orf_id: Optional[str] = None
    original_orf_name: Optional[str] = Field(default=None, description="ex.: miPEP165a")
    original_orf_type: Optional[str] = Field(default=None, description="Tipo como o artigo escreve")
    associated_mirna: Optional[str] = Field(default=None, description="ex.: pri-miR165a")
    gene_id: Optional[str] = None
    transcript_id: Optional[str] = None
    Chr: Optional[str] = None
    Start: Optional[int] = None
    End: Optional[int] = None
    Strand: Optional[Literal["+", "-"]] = None
    aa_orf_sequence: Optional[str] = None
    nt_orf_sequence: Optional[str] = None
    aa_orf_length: Optional[int] = None
    start_codon: Optional[str] = None
    original_evidence: Optional[str] = None
    tissue_or_cell: Optional[str] = None
    functional_information: Optional[str] = None
    evidence: list[Evidence] = Field(default_factory=list)


class TextOrfList(BaseModel):
    orfs: list[TextOrf] = Field(default_factory=list)


class PaperExtraction(BaseModel):
    """Resposta completa da IA para o texto do artigo."""

    paper: PaperMetadata
    text_orfs: list[TextOrf] = Field(
        default_factory=list,
        description="Só ORFs descritas individualmente no texto. Listas grandes ficam nas suplementares.",
    )


class TableMapping(BaseModel):
    """Como uma tabela suplementar se encaixa no esquema. O código aplica
    o mapeamento a todas as linhas; a IA só olha o cabeçalho."""

    contains_orfs: bool = Field(description="True se cada linha da tabela é uma ORF/peptídeo")
    header_row: int = Field(
        default=0, description="Índice (0-based) da linha que contém os nomes das colunas"
    )
    column_map: dict[str, str] = Field(
        default_factory=dict,
        description="campo_do_esquema -> nome EXATO da coluna da tabela. Pode usar 'coord_string'.",
    )
    constants: dict[str, str] = Field(
        default_factory=dict,
        description="campo_do_esquema -> valor fixo para todas as linhas (ex.: original_orf_type='uORF')",
    )
    row_filter: Optional[dict[str, str]] = Field(
        default=None,
        description="Opcional: {coluna: valor} para manter só as linhas cuja coluna é igual ao valor",
    )
    notes: Optional[str] = None
