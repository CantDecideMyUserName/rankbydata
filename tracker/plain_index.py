from django.db import migrations


# AlterField would rewrite or lock the table
class DropPlainIndex(migrations.AlterField):
    def _model(self, app_label, schema_editor, state):
        model = state.apps.get_model(app_label, self.model_name)
        return model if self.allow_migrate_model(schema_editor.connection.alias, model) else None

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        model = self._model(app_label, schema_editor, from_state)
        if model is None:
            return
        column, db = model._meta.get_field(self.name).column, schema_editor.connection
        with db.cursor() as cur:
            found = db.introspection.get_constraints(cur, model._meta.db_table)
        for name, c in found.items():
            if c["index"] and c["columns"] == [column] and not (c["unique"] or c["primary_key"] or c["foreign_key"]):
                schema_editor.execute(f"DROP INDEX {schema_editor.quote_name(name)}")

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        model = self._model(app_label, schema_editor, to_state)
        if model is not None:
            schema_editor.execute(schema_editor._create_index_sql(model, fields=[model._meta.get_field(self.name)]))
