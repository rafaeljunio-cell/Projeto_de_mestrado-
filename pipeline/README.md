# Pipeline de extração (roda no seu computador, com Llama)

O pipeline lê uma pasta do Google Drive com os artigos (PDF e material suplementar),
extrai os dados de sORFs/miPEPs campo a campo com um modelo Llama rodando no próprio
computador (pelo Ollama, gratuito e sem internet), valida tudo e atualiza o site.
Nada roda sozinho: você inicia quando quiser.

## Como a extração funciona

A IA **não escreve nada**. Cada campo do banco vira uma pergunta específica, feita
separadamente, e a resposta é conferida pelo código:

| O que | Como é extraído | Conferência |
|---|---|---|
| DOI e códigos de acesso (GEO, SRA, PRIDE...) | expressão regular, **sem IA** | formato do código |
| Título, citação, espécie, genoma, métodos, tecidos | uma pergunta por campo; a IA só pode **copiar** um trecho dos parágrafos relevantes | a resposta precisa estar no PDF palavra por palavra; senão vira NA e o motivo vai para o relatório |
| ORFs descritas no texto (miPEPs) | 1) quais nomes aparecem; 2) uma pergunta por campo de cada ORF | nomes e respostas precisam estar no texto; a sequência só entra se estiver escrita no artigo |
| Planilhas | uma pergunta **por coluna do banco**: "qual coluna tem X?"; a IA só pode escolher um cabeçalho que existe ou NENHUMA | o código confere o conteúdo (proteína, DNA, número, fita); se não bater, a coluna é recusada |
| Linhas das planilhas | copiadas pelo código (pandas), **sem IA** | tradução nt→aa, tamanhos, coordenadas |
| Cromossomo e transcrito, quando só há Start/End | cruzamento com o GTF suplementar, **sem IA** | só quando a coordenada cai num único cromossomo |

Depois o código padroniza os termos com o vocabulário controlado (`vocab/*.yaml`) e
valida cada ORF. O que der erro vai para `revisao.csv`.

## Instalação (uma vez só)

1. **Python 3.10 ou mais novo**: https://www.python.org/downloads/ (no Windows, marque
   "Add Python to PATH" na instalação).
2. **Ollama**: https://ollama.com/download. Ele roda o modelo Llama no seu computador.
3. **Google Drive para computador**: https://www.google.com/drive/download/. Ele faz a
   pasta do Drive aparecer como uma pasta comum (no Windows, normalmente `G:\Meu Drive`).
4. **Este repositório**: baixe pelo GitHub Desktop ou pelo botão Code → Download ZIP.
5. Dê dois cliques em **`instalar.bat`** (Windows) ou rode `./instalar.sh` (Mac/Linux).
   Ele instala as bibliotecas e baixa o modelo `llama3.1:8b` (cerca de 5 GB).

## Uso

1. No Google Drive, crie uma pasta para os artigos e, dentro dela, **uma subpasta por
   artigo** com o PDF e os arquivos suplementares:

   ```
   Meu Drive/Mestrado/artigos/
   ├── P1_Liang2021_milho/
   │   ├── fpls-12-695439.pdf        # o maior PDF é tratado como o artigo
   │   ├── Data_Sheet_1.xlsx
   │   ├── Data_Sheet_2.xlsx
   │   └── meta.yaml                 # opcional: artigo, DOI, species, genome_version
   └── P2_.../
   ```

2. Abra `pipeline/config.yaml` num editor de texto e ajuste `pasta_artigos` para essa pasta.
3. Abra o Ollama.
4. Dê dois cliques em **`rodar_extracao.bat`** (ou `./rodar_extracao.sh`).

Os resultados ficam em `_resultados/`, dentro da própria pasta do Drive:

| Arquivo | Conteúdo |
|---|---|
| `relatorio.md` | resumo por artigo: ORFs, ok/aviso/erro, respostas descartadas, colunas recusadas |
| `sorfs.csv` | as ORFs extraídas, nas 57 colunas do banco |
| `qc.csv` | status de validação e nível de evidência de cada ORF |
| `revisao.csv` | só os registros com erro, para revisar à mão |
| `termos_nao_mapeados.csv` | termos que o vocabulário ainda não conhece |
| `<artigo>/extracao.json` | trilha de auditoria: cada resposta e o trecho de onde saiu |

Com `publicar_no_site: true`, os dados também vão para `public/data/`. Para o site
mostrar, envie essas mudanças ao GitHub (no GitHub Desktop: Commit e Push).

Rodar de novo é rápido: as respostas ficam guardadas em `_resultados/.cache`, e só
artigos novos ou alterados são consultados.

## Desempenho e escolha do modelo

* Mínimo de 8 GB de RAM; com 16 GB fica confortável. Com placa de vídeo (NVIDIA ou
  Mac M1/M2/M3) é bem mais rápido.
* Cada artigo faz umas 20 a 60 perguntas curtas. Em computador sem placa de vídeo,
  conte de 5 a 30 minutos por artigo.
* `contexto` no `config.yaml`: 16384 para 8 GB de RAM; 32768 se houver memória sobrando.
* Outros modelos gratuitos do Ollama também servem; troque `modelo` no `config.yaml`
  e rode `ollama pull <nome>`. Modelos de 7 a 8 bilhões de parâmetros, como
  `llama3.1:8b` ou `qwen2.5:7b`, são um bom equilíbrio para extração.

## Medir a taxa de acerto

Cure à mão alguns artigos e compare:

```bash
python -m sorf_pipeline evaluate --pred <_resultados>/sorfs.csv --gold curadoria_manual.csv --out avaliacao
```

## Outros comandos

```bash
cd pipeline
python -m sorf_pipeline run --articles "G:/Meu Drive/Mestrado/artigos" --only P1_Liang2021_milho
python -m sorf_pipeline qc --csv ../public/data/sorfs.csv --out ../output/qc_banco   # valida um CSV, sem IA
python -m pytest -q tests                                                         # testes
```

Com uma chave de API (`ANTHROPIC_API_KEY` ou `GEMINI_API_KEY` no ambiente) e
`provedor: auto`, o mesmo pipeline usa a API em vez do modelo local.

## Limites conhecidos

* PDFs escaneados sem camada de texto não são lidos (passe OCR antes).
* Tabelas que estão só como imagem no PDF não são lidas; use a planilha suplementar.
* `orf_type` fica vazio quando o artigo não classifica as ORFs (ex.: chama todas de "sORF").
