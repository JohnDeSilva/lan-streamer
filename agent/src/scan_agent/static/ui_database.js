/**
 * Database Explorer & SQL Console UI.
 */
import { api } from "./api.js";
import { escapeHtml } from "./logic.js";
import { appState, showAlert, openModal, closeModal } from "./ui_state.js";

// -------------------------------------------------------------
// 7. Database Explorer & SQL Console
// -------------------------------------------------------------
let dbCurrentTable = "";
let dbTotalRows = 0;
let dbCurrentColumns = [];
let dbCurrentPrimaryKeyColumns = [];
let dbCurrentRows = [];
let dbEditingRowContext = null;

export function formatDbCellValue(value) {
    if (value === null || value === undefined) {
        return '<span style="color: var(--text-muted);">NULL</span>';
    }
    const text = String(value);
    const truncated = text.length > 80 ? `${text.slice(0, 77)}...` : text;
    return escapeHtml(truncated);
}

export async function loadDatabaseTab() {
    try {
        const tables = await api.getDatabaseTables();
        const select = document.getElementById("dbTableSelect");
        if (!select) return;
        const previousTable = dbCurrentTable || select.value;
        select.innerHTML = "";
        tables.forEach((tableInfo) => {
            const option = document.createElement("option");
            option.value = tableInfo.name;
            option.textContent = `${tableInfo.name} (${tableInfo.row_count} rows)`;
            select.appendChild(option);
        });
        if (tables.length > 0) {
            const hasPrevious = tables.some((tableInfo) => tableInfo.name === previousTable);
            dbCurrentTable = hasPrevious ? previousTable : tables[0].name;
            select.value = dbCurrentTable;
            await loadDatabaseTableRows();
        }
    } catch (error) {
        showAlert(`Failed loading database tables: ${error.message}`, "error");
    }
}

export async function loadDatabaseTableRows() {
    const select = document.getElementById("dbTableSelect");
    const tableName = select ? select.value : dbCurrentTable;
    if (!tableName) return;
    dbCurrentTable = tableName;
    const searchInput = document.getElementById("dbRowSearch");
    const search = searchInput ? searchInput.value.trim() : "";

    try {
        const params = { limit: appState.dbPageLimit, offset: appState.dbCurrentOffset };
        if (search) params.search = search;
        const payload = await api.getDatabaseTableRows(tableName, params);
        dbCurrentColumns = payload.columns || [];
        dbCurrentPrimaryKeyColumns = payload.primary_key || [];
        dbCurrentRows = payload.rows || [];
        dbTotalRows = payload.total || 0;

        const thead = document.getElementById("dbRowsHead");
        const tbody = document.getElementById("dbRowsBody");
        const pageInfo = document.getElementById("dbPageInfo");
        const hasPrimaryKey = dbCurrentPrimaryKeyColumns.length > 0;

        thead.innerHTML = `<tr>${dbCurrentColumns.map((col) => `<th>${escapeHtml(col.name)}</th>`).join("")}${hasPrimaryKey ? "<th>Actions</th>" : ""}</tr>`;

        if (dbCurrentRows.length === 0) {
            const colspan = dbCurrentColumns.length + (hasPrimaryKey ? 1 : 0);
            tbody.innerHTML = `<tr><td colspan="${Math.max(colspan, 1)}" style="color: var(--text-muted); text-align: center;">No rows found.</td></tr>`;
        } else {
            tbody.innerHTML = dbCurrentRows.map((row, rowIndex) => {
                const cells = dbCurrentColumns.map((col) => `<td title="${escapeHtml(row[col.name] ?? "")}">${formatDbCellValue(row[col.name])}</td>`).join("");
                const actions = hasPrimaryKey
                    ? `<td style="white-space: nowrap;">
                        <button class="btn btn-secondary btn-sm" data-db-action="edit" data-row-index="${rowIndex}">Edit</button>
                        <button class="btn btn-danger btn-sm" data-db-action="delete" data-row-index="${rowIndex}">Delete</button>
                    </td>`
                    : "";
                return `<tr>${cells}${actions}</tr>`;
            }).join("");
        }

        const startRow = dbTotalRows === 0 ? 0 : appState.dbCurrentOffset + 1;
        const endRow = Math.min(appState.dbCurrentOffset + dbCurrentRows.length, dbTotalRows);
        pageInfo.textContent = `Showing ${startRow}-${endRow} of ${dbTotalRows} rows`;
        document.getElementById("btnDbPrevPage").disabled = appState.dbCurrentOffset <= 0;
        document.getElementById("btnDbNextPage").disabled = appState.dbCurrentOffset + appState.dbPageLimit >= dbTotalRows;
    } catch (error) {
        showAlert(`Failed loading table rows: ${error.message}`, "error");
    }
}

export function buildRowPrimaryKey(row) {
    const primaryKey = {};
    dbCurrentPrimaryKeyColumns.forEach((columnName) => {
        primaryKey[columnName] = row[columnName];
    });
    return primaryKey;
}

export function openDbEditModal(rowIndex) {
    const row = dbCurrentRows[rowIndex];
    if (!row) return;
    dbEditingRowContext = {
        tableName: dbCurrentTable,
        primaryKey: buildRowPrimaryKey(row),
        originalRow: row,
    };
    document.getElementById("dbEditModalTitle").textContent = `Edit ${dbCurrentTable} Row`;
    const fieldsContainer = document.getElementById("dbEditFields");
    fieldsContainer.innerHTML = "";

    dbCurrentColumns.forEach((col) => {
        const isPrimaryKey = dbCurrentPrimaryKeyColumns.includes(col.name);
        const value = row[col.name];
        const group = document.createElement("div");
        group.className = "form-group";
        const label = document.createElement("label");
        label.textContent = `${col.name} (${col.type})${isPrimaryKey ? " [PK]" : ""}`;
        group.appendChild(label);

        const input = document.createElement("input");
        input.type = "text";
        input.className = "form-control";
        input.dataset.colName = col.name;
        input.dataset.colType = col.type;
        input.dataset.isNull = value === null || value === undefined ? "true" : "false";
        input.value = value === null || value === undefined ? "" : String(value);
        if (value === null || value === undefined) {
            input.placeholder = "NULL";
        }
        if (isPrimaryKey) {
            input.disabled = true;
        }
        group.appendChild(input);
        fieldsContainer.appendChild(group);
    });
    openModal("dbEditModal");
}

export function coerceDbInputValue(rawValue, colType, originalValue) {
    if (rawValue === "" && originalValue === null) {
        return null;
    }
    const upperType = String(colType || "").toUpperCase();
    if (upperType.includes("BOOL")) {
        if (rawValue === "") return null;
        return rawValue.toLowerCase() === "true" || rawValue === "1";
    }
    if (upperType.includes("INT")) {
        if (rawValue === "") return null;
        const parsed = Number.parseInt(rawValue, 10);
        return Number.isNaN(parsed) ? rawValue : parsed;
    }
    if (upperType.includes("FLOAT") || upperType.includes("REAL") || upperType.includes("NUMERIC")) {
        if (rawValue === "") return null;
        const parsed = Number.parseFloat(rawValue);
        return Number.isNaN(parsed) ? rawValue : parsed;
    }
    return rawValue;
}

export async function saveDbEditRow() {
    if (!dbEditingRowContext) return;
    const inputs = document.querySelectorAll("#dbEditFields input[data-col-name]");
    const updates = {};
    inputs.forEach((input) => {
        if (input.disabled) return;
        const colName = input.dataset.colName;
        const originalValue = dbEditingRowContext.originalRow[colName];
        const nextValue = coerceDbInputValue(input.value, input.dataset.colType, originalValue);
        if (nextValue !== originalValue) {
            updates[colName] = nextValue;
        }
    });

    if (Object.keys(updates).length === 0) {
        closeModal("dbEditModal");
        return;
    }

    try {
        await api.updateDatabaseRow(dbEditingRowContext.tableName, dbEditingRowContext.primaryKey, updates);
        closeModal("dbEditModal");
        showAlert("Database row updated", "success");
        await loadDatabaseTab();
    } catch (error) {
        showAlert(`Failed updating row: ${error.message}`, "error");
    }
}

export async function deleteDbRow(rowIndex) {
    const row = dbCurrentRows[rowIndex];
    if (!row) return;
    const primaryKey = buildRowPrimaryKey(row);
    const label = JSON.stringify(primaryKey);
    if (!confirm(`Delete row ${label} from "${dbCurrentTable}"?`)) return;

    try {
        await api.deleteDatabaseRow(dbCurrentTable, primaryKey);
        showAlert("Database row deleted", "success");
        await loadDatabaseTab();
    } catch (error) {
        showAlert(`Failed deleting row: ${error.message}`, "error");
    }
}

export async function runDbSqlQuery() {
    const sqlInput = document.getElementById("dbSqlInput");
    const sql = sqlInput ? sqlInput.value.trim() : "";
    if (!sql) {
        showAlert("Enter a SQL query first", "error");
        return;
    }
    const meta = document.getElementById("dbQueryResultMeta");
    const container = document.getElementById("dbQueryResultContainer");
    const thead = document.getElementById("dbQueryResultHead");
    const tbody = document.getElementById("dbQueryResultBody");

    try {
        const result = await api.executeDatabaseQuery(sql);
        if (result.columns && result.columns.length > 0) {
            meta.textContent = `${result.row_count} row(s) returned`;
            thead.innerHTML = `<tr>${result.columns.map((col) => `<th>${escapeHtml(col)}</th>`).join("")}</tr>`;
            tbody.innerHTML = (result.rows || []).map((row) =>
                `<tr>${result.columns.map((col) => `<td>${formatDbCellValue(row[col])}</td>`).join("")}</tr>`
            ).join("");
            container.style.display = "block";
        } else {
            meta.textContent = `Query executed (${result.affected_rows ?? 0} row(s) affected)`;
            thead.innerHTML = "";
            tbody.innerHTML = "";
            container.style.display = "none";
            await loadDatabaseTab();
        }
    } catch (error) {
        meta.textContent = "";
        container.style.display = "none";
        showAlert(`SQL error: ${error.message}`, "error");
    }
}

export async function runDbCleanup() {
    if (!confirm("Remove orphaned libraries, empty series/movies, and dangling media files?")) return;
    try {
        const summary = await api.cleanupDatabase();
        showAlert(
            `Cleanup complete: ${summary.deleted_libraries} libraries, ${summary.deleted_series} series, ${summary.deleted_movies} movies, ${summary.deleted_media_files} media files removed.`,
            "success"
        );
        await loadDatabaseTab();
    } catch (error) {
        showAlert(`Cleanup failed: ${error.message}`, "error");
    }
}
