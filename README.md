# obsidian-vault-mcp

MCP local, em Python com [FastMCP](https://gofastmcp.com), que lê um vault Obsidian e repositórios de skills direto do git.

O git aqui é só transporte de arquivos. Toda chamada busca a última versão da `main` do remoto e lê dela: não há histórico nem escolha de branch ou versão. Vale qualquer host git, porque nenhuma API é usada.

## O que ele oferece

| Tool | Para quê |
|---|---|
| `grep` | Encontra os arquivos que mencionam um termo, sempre em todos os repos da config. Devolve repo (`user/repo`), caminho, frontmatter, tamanho, número de ocorrências e trechos. |
| `get` | Abre o arquivo completo, a partir do `path` e do `repo` devolvidos pelo `grep`, ou só do nome. Sem `repo`, procura em todos; nome repetido devolve as opções. |
| `list_resources`, `read_resource` | Dão acesso às skills em clientes que só enxergam tools. |

As skills seguem a [extensão de Skills do FastMCP](https://gofastmcp.com/docs/servers/skills), em `skill://<origem>/<skill>/SKILL.md`. Elas são montadas em memória a partir do repo de origem e nunca copiadas para cá.

## Instalação

Requer Linux ou macOS, `git` 2.29+, Python 3.12+ e [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

Crie `~/.config/obsidian-vault-mcp/config.json` a partir de [config.example.json](config.example.json):

```json
{
  "vault": { "url": "git@github.com:you/your-vault.git" },
  "skills": [
    { "name": "skills", "url": "git@github.com:you/skills.git" }
  ]
}
```

Para usar outro repo de skills, acrescente uma linha em `skills`. A config é relida a cada chamada, sem reiniciar o servidor. A variável `OBSIDIAN_VAULT_MCP_CONFIG` aponta para outro arquivo.

Depois registre o executável no cliente, com caminho absoluto. No Claude Code:

```bash
claude mcp add --scope user obsidian-vault-mcp -- "$PWD/.venv/bin/obsidian-vault-mcp"
```

## Autenticação

O servidor chama o `git` da máquina, então valem suas chaves SSH, credential helpers e `~/.gitconfig`. Ele não guarda credenciais nem pede senha. Se `git ls-remote <url>` funciona sem perguntar nada, o MCP também funciona.

Aplicativos gráficos podem não repassar `SSH_AUTH_SOCK`. Se a sua chave depende do ssh-agent, inclua essa variável no registro do MCP.

## Limites

- Só aparece o que está na `main` do remoto. Edições locais entram depois do push.
- Sem rede não há resposta: se a busca falha, a chamada devolve erro em vez de conteúdo antigo. Se só um repo falha, o `grep` responde com os outros e o lista em `unavailable_repos`.
- Uma skill leva junto só os arquivos da própria pasta. O resto do repo, como playbooks e templates, é lido com `grep` e `get`. Skills inválidas (por exemplo, com nome diferente da pasta) são puladas, com aviso no log.
- O git precisa baixar os objetos para lê-los. Eles ficam em `~/.cache/obsidian-vault-mcp`, sem arquivos extraídos, e servem só para o próximo fetch ser rápido. A pasta contém os dados do vault e pode ser apagada a qualquer momento.

## Desenvolvimento

```bash
uv run pytest
uv run ruff check .
```
