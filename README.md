# sql-mig-lint

Checklist executável para revisão de migrações SQL em equipe (Python 3.13, apenas stdlib, zero dependências externas).

O parser separa statements respeitando literais string (`'...'` com escape `''`), comentários (`--` e `/* */`) e blocos `BEGIN ... END` de triggers. Todas as regras são avaliadas apenas sobre o código SQL sem comentários nem conteúdo de strings, evitando falsos positivos.

## Regras de revisão

| Regra | Severidade padrão | Descrição |
| --- | --- | --- |
| `DROP_TABLE` | `error` | Bloqueia `DROP TABLE`. |
| `DROP_COLUMN` | `error` | Bloqueia `ALTER TABLE ... DROP COLUMN`. |
| `TRUNCATE_TABLE` | `error` | Bloqueia `TRUNCATE TABLE`. |
| `DELETE_WITHOUT_WHERE` | `error` | Exige cláusula `WHERE` em `DELETE`. |
| `UPDATE_WITHOUT_WHERE` | `error` | Exige cláusula `WHERE` em `UPDATE`. |
| `ADD_COLUMN_NOT_NULL_NO_DEFAULT` | `error` | Exige `DEFAULT` ao adicionar coluna `NOT NULL`. |
| `CREATE_TABLE_WITHOUT_IF_NOT_EXISTS` | `warning` | Recomenda `IF NOT EXISTS` em `CREATE TABLE`. |
| `CREATE_INDEX_WITHOUT_IF_NOT_EXISTS` | `warning` | Recomenda `IF NOT EXISTS` em `CREATE INDEX`. |
| `DROP_WITHOUT_IF_EXISTS` | `warning` | Recomenda `IF EXISTS` em `DROP`. |
| `SELECT_STAR_IN_INSERT` | `warning` | Evita `SELECT *` em `INSERT INTO`. |

As severidades podem ser ajustadas ou desativadas em um arquivo JSON:

```json
{
  "DROP_TABLE": "warning",
  "CREATE_TABLE_WITHOUT_IF_NOT_EXISTS": "off"
}
```

## Uso no CI

Lint com dry-run em SQLite em memória (`PRAGMA foreign_keys = ON`):

```bash
python3 -m sql_mig_lint.cli migrations/ --dry-run
```

Relatório JSON falhando também em `warning`:

```bash
python3 -m sql_mig_lint.cli migrations/ --dry-run --fail-on warning --format json
```

Aplicando overrides de severidade:

```bash
python3 -m sql_mig_lint.cli migrations/ --config mig-lint.json --dry-run
```

### Checklist de revisão de PR

1. A migração roda do zero em `--dry-run` sem erro de sintaxe ou chave estrangeira.
2. Nenhuma operação destrutiva (`DROP_TABLE`, `DROP_COLUMN`, `TRUNCATE_TABLE`) passa sem aprovação explícita.
3. Comandos `UPDATE` e `DELETE` restringem o escopo com `WHERE`.
4. Novas colunas `NOT NULL` definem `DEFAULT`.
5. Tabelas e índices usam `IF NOT EXISTS` quando a idempotência for desejável.

### Códigos de saída

- `0`: sem violações no nível configurado e dry-run aprovado (quando habilitado).
- `1`: violação encontrada ou falha no dry-run.
- `2`: erro de caminho, extensão ou configuração JSON inválida.

## Testes

```bash
python3 -m unittest discover -s tests -v
```
