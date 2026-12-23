import collections

from ayon_core.pipeline import InventoryAction, registered_host
from ayon_core.pipeline.load import LoadContext


class RemoveAndLoad(InventoryAction):
    """Delete inventory item and reload it."""

    label = "Remove and load"
    icon = "refresh"

    def process(self, containers):
        load_context = LoadContext(registered_host())
        items = []
        repre_ids_by_project = collections.defaultdict(set)
        for record in containers:
            object_name = record["objectName"]
            item = load_context.get_container_by_id(object_name)
            if item is None:
                raise RuntimeError(
                    f"Container '{object_name}' was not found,"
                    " can't remove and load it"
                )
            items.append(item)
            repre_ids_by_project[item.project_name].add(item.representation_id)

        contexts = {}
        for project_name, repre_ids in repre_ids_by_project.items():
            contexts.update(load_context.get_representation_contexts(
                repre_ids, project_name
            ))

        errors = []
        items_by_plugin_id = collections.defaultdict(list)
        for item in items:
            context = contexts.get(item.representation_id)
            if context is None:
                self.log.warning(
                    "Skipping remove and load because representation id is not"
                    f" found in database: '{item.representation_id}'"
                )
                continue
            # Don't remove what can't be loaded again
            plugin = load_context.get_plugin(item.load_plugin_identifier)
            error = load_context.get_compatibility_error(plugin, context)
            if error:
                errors.append(error)
                continue
            items_by_plugin_id[plugin.identifier].append(item)

        for plugin_id, plugin_items in items_by_plugin_id.items():
            remove_result = load_context.remove_containers(plugin_items)
            load_result = load_context.load_representations(plugin_id, [
                contexts[item_result.item.representation_id]
                for item_result in remove_result.items
                if item_result.success
            ])
            errors.extend(
                item_result.error
                for item_result in remove_result.errors + load_result.errors
            )
        if errors:
            raise RuntimeError(
                "Failed to remove and load containers: "
                + ", ".join(errors)
            )
