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

        items_by_plugin_id = collections.defaultdict(list)
        for item in items:
            if item.representation_id not in contexts:
                self.log.warning(
                    "Skipping remove and load because representation id is not"
                    f" found in database: '{item.representation_id}'"
                )
                continue
            items_by_plugin_id[item.load_plugin_identifier].append(item)

        errors = []
        for plugin_id, plugin_items in items_by_plugin_id.items():
            remove_result = load_context.remove_containers(plugin_items)
            load_result = load_context.load_representations(plugin_id, [
                contexts[item_result.item.representation_id]
                for item_result in remove_result.items
                if item_result.success
            ])
            errors.extend(remove_result.errors + load_result.errors)
        if errors:
            raise RuntimeError(
                "Failed to remove and load containers: "
                + ", ".join(error.error for error in errors)
            )
