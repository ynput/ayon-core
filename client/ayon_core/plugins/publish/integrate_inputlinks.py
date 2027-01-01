import collections
from typing import Any, Iterable, Optional, Union

import pyblish.api

import ayon_api
from ayon_core.pipeline.publish.input_versions import (
    InputVersion,
    LinkPayload
)


LinksByType = dict[str, list[LinkPayload]]

_INPUT_LINKS_QUERY = """
query InputLinks(
    $projectName: String!
    $versionIds: [String!]!
    $versionsCount: Int!
    $linkTypes: [String!]!
) {
    project(name: $projectName) {
        versions(ids: $versionIds, first: $versionsCount) {
            edges {
                node {
                    id
                    links(linkTypes: $linkTypes, direction: "in", first: 300) {
                        pageInfo {
                            hasNextPage
                        }
                        edges {
                            linkType
                            entityId
                        }
                    }
                }
            }
        }
    }
}
"""


def create_links_bulk(
    project_name: str,
    link_payloads: list[LinkPayload],
):
    """Create multiple links in AYON in a single request."""
    if not link_payloads:
        return

    links = []
    for link_payload in link_payloads:
        full_link_type_name = ayon_api.get_full_link_type_name(
            link_payload.link_type, "version", "version"
        )
        link = {
            "input": link_payload.input_id,
            "output": link_payload.output_id,
            "linkType": full_link_type_name,
        }
        if link_payload.data:
            link["data"] = link_payload.data
        links.append(link)

    response = ayon_api.post(
        f"projects/{project_name}/links/bulk",
        links=links
    )
    response.raise_for_status()


class IntegrateInputLinksAYON(pyblish.api.ContextPlugin):
    """Connecting version level dependency links

    Handles links:
        - generative - what gets produced from workfile
        - reference - what was loaded into workfile

    It expects workfile instance is being published.
    """

    order = pyblish.api.IntegratorOrder + 0.2
    label = "Connect Dependency InputLinks AYON"

    def process(self, context: pyblish.api.Context):
        """Connect dependency links for all instances, globally

        Code steps:
        - filter instances that integrated version
            - have "versionEntity" entry in data
        - separate workfile instance within filtered instances
        - when workfile instance is available:
            - link all `loadedVersions` as input of the workfile
            - link workfile as input of all other integrated versions
        - link version's inputs if it's instance have "inputVersions" entry
        -

        inputVersions:
            The "inputVersions" in instance.data should be a list of
            version ids (str), which are the dependencies of the publishing
            instance that should be extracted from working scene by the DCC
            specific publish plugin.
        """

        workfile_instance, other_instances = self.split_instances(context)

        # Variable where links are stored in submethods
        new_links_by_type: LinksByType = collections.defaultdict(list)

        self.create_workfile_links(
            workfile_instance, other_instances, new_links_by_type)

        self.create_generative_links(other_instances, new_links_by_type)

        self.create_links_on_server(context, new_links_by_type)

    def split_instances(
        self,
        context: pyblish.api.Context
    ) -> tuple[Union[pyblish.api.Instance, None], list[pyblish.api.Instance]]:
        """Separates published instances into workfile and other.

        Returns:
            tuple[
                pyblish.plugin.Instance | None,
                list(pyblish.plugin.Instance)
            ]: workfile instance and list of other instances
        """
        workfile_instance = None
        other_instances = []

        for instance in context:
            # Skip inactive instances
            if not instance.data.get("publish", True):
                continue

            if not instance.data.get("versionEntity"):
                self.log.debug(
                    "Instance {} doesn't have version.".format(instance))
                continue

            product_base_type = instance.data.get("productBaseType")
            if not product_base_type:
                product_base_type = instance.data["productType"]

            if product_base_type == "workfile":
                workfile_instance = instance
            else:
                other_instances.append(instance)
        return workfile_instance, other_instances

    def add_link(
        self,
        new_links_by_type: LinksByType,
        link_type: str,
        input_id: str,
        output_id: str,
        data: dict[str, Any],
    ):
        """Add dependency link data into temporary variable.

        Args:
            new_links_by_type (LinksByType): Object where output is stored.
            link_type (str): Type of link, one of 'reference' or 'generative'
            input_id (str): Input version id.
            output_id (str): Output version id.
            data (dict[str, Any]): Link metadata.
        """
        new_links_by_type[link_type].append(
            LinkPayload(
                input_id=input_id,
                output_id=output_id,
                data=data,
                link_type=link_type,
            )
        )

    def create_workfile_links(
        self,
        workfile_instance: Optional[pyblish.api.Instance],
        other_instances: list[pyblish.api.Instance],
        new_links_by_type: LinksByType,
    ):
        """Adds links (generative and reference) for workfile.

        Args:
            workfile_instance (Optional[pyblish.plugin.Instance]): Published
                workfile.
            other_instances (list[pyblish.plugin.Instance]): Other published
                instances
            new_links_by_type (LinksByType): Dictionary collecting new created
                links by its type.
        """
        if workfile_instance is None:
            self.log.debug("No workfile in this publish session.")
            return

        workfile_version_id = workfile_instance.data["versionEntity"]["id"]
        # link workfile to all publishing versions
        for instance in other_instances:
            self.add_link(
                new_links_by_type,
                link_type="generative",
                input_id=workfile_version_id,
                output_id=instance.data["versionEntity"]["id"],
                data={}
            )

        loaded_versions = workfile_instance.context.data.get("loadedVersions")
        if not loaded_versions:
            return

        # link all loaded versions in scene into workfile
        for input_version in loaded_versions:
            input_version = InputVersion.from_value(input_version)
            self.add_link(
                new_links_by_type,
                link_type="reference",
                input_id=input_version.version_id,
                output_id=workfile_version_id,
                data=input_version.data
            )

    def create_generative_links(
        self,
        other_instances: list[pyblish.api.Instance],
        new_links_by_type: LinksByType,
    ):
        for instance in other_instances:
            input_versions = instance.data.get("inputVersions")
            if not input_versions:
                continue

            version_entity = instance.data["versionEntity"]
            for input_version in input_versions:
                input_version = InputVersion.from_value(input_version)
                self.add_link(
                    new_links_by_type,
                    link_type="generative",
                    input_id=input_version.version_id,
                    output_id=version_entity["id"],
                    data=input_version.data,
                )

    def _get_existing_links(
        self,
        project_name: str,
        link_types: Iterable[str],
        output_ids: set[str],
    ) -> set[tuple[str, str, str]]:
        """Find existing links to the inputs of given versions.

        Looks for the inputs of the published versions, because those have
        few links or none yet. The input versions may be used by any number
        of other versions.

        Args:
            project_name (str): Name of project.
            link_types (Iterable[str]): Types of links.
            output_ids (set[str]): Ids of versions to find input links for.

        Returns:
            set[tuple[str, str, str]]: Link type, input version id and output
                version id of each existing link.
        """
        # NOTE: 'ayon_api.get_versions_links' sends a request per version
        response = ayon_api.query_graphql(
            _INPUT_LINKS_QUERY,
            {
                "projectName": project_name,
                "versionIds": list(output_ids),
                "versionsCount": len(output_ids),
                "linkTypes": list(link_types),
            }
        )
        if response.errors:
            raise RuntimeError(
                f"Failed to query existing links: {response.errors}"
            )

        links_by_output_id = {}
        incomplete_ids = set()
        for edge in response.data["data"]["project"]["versions"]["edges"]:
            version = edge["node"]
            links = version["links"]
            if links["pageInfo"]["hasNextPage"]:
                incomplete_ids.add(version["id"])
            else:
                links_by_output_id[version["id"]] = links["edges"]

        if incomplete_ids:
            links_by_output_id.update(ayon_api.get_versions_links(
                project_name, incomplete_ids, link_types, "in"
            ))

        return {
            (link["linkType"], link["entityId"], output_id)
            for output_id, links in links_by_output_id.items()
            for link in links
        }

    def create_links_on_server(
        self,
        context: pyblish.api.Context,
        new_links: LinksByType,
    ):
        """Create new links on server."""
        if not new_links:
            return

        project_name: str = context.data["projectName"]

        # Make sure link types are available on server
        for link_type in new_links.keys():
            ayon_api.make_sure_link_type_exists(
                project_name, link_type, "version", "version"
            )

        existing_links = self._get_existing_links(
            project_name,
            new_links.keys(),
            {
                link_payload.output_id
                for link_payloads in new_links.values()
                for link_payload in link_payloads
            },
        )

        # Define new links to create
        links_to_create = []
        for link_type, link_payloads in new_links.items():
            # Make sure there are no duplicates of src > dst ids and merge
            # metadata if multiple links are found.
            mapping: dict[tuple[str, str], dict] = collections.defaultdict(
                dict
            )
            for link_payload in link_payloads:
                connection = (link_payload.input_id, link_payload.output_id)
                mapping[connection].update(link_payload.data)

            for (input_id, output_id), data in mapping.items():
                # Skip creation of link if already exists
                # NOTE: AYON server does not support
                #     to have same links
                if (link_type, input_id, output_id) in existing_links:
                    continue

                links_to_create.append(
                    LinkPayload(
                        input_id=input_id,
                        output_id=output_id,
                        data=data,
                        link_type=link_type,
                    )
                )

        # Create link themselves
        self.log.debug(f"Generating {len(links_to_create)} links")
        if ayon_api.get_server_version_tuple() >= (1, 15, 8):
            create_links_bulk(project_name, links_to_create)
        else:
            for link_payload in links_to_create:
                ayon_api.create_link(
                    project_name,
                    link_payload.link_type,
                    link_payload.input_id,
                    "version",
                    link_payload.output_id,
                    "version",
                    data=link_payload.data,
                )
