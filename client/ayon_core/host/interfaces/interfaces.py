import contextlib
from abc import abstractmethod

from ayon_core.host.abstract import AbstractHost

from .exceptions import MissingMethodsError


class ILoadHost(AbstractHost):
    """Host that can list containers loaded by load plugins.

    The loading logic lives in load plugins. The host lists the containers
        in the scene once for all load plugins, see 'get_containers'.
    """

    @staticmethod
    def validate_load_methods(host: AbstractHost) -> None:
        """Validate implemented methods of "old type" host for load workflow.

        Args:
            host (AbstractHost): Object of host to validate.

        """
        pass

    def get_containers(self):
        """Containers in the scene, the way the host stores them.

        'LoadContext' calls this once and gives each load plugin the records
            with its identifier in 'loader'. Records of unknown loaders are
            still listed, so missing load plugins can be detected.

        Load plugins that keep their containers somewhere this does not
            look override 'LoadPlugin.collect_containers'.

        Returns:
            list[dict]: Container records. Each has at least 'objectName',
                'loader', 'representation' and 'project_name'. Records may
                hold scene objects, e.g. the node. A record has a unique
                'scene_identifier' when 'objectName' is not unique in the
                scene, e.g. the name of a node inside a node tree.
        """
        return []

    @contextlib.contextmanager
    def load_operation(self, operation: str):
        """Scope of one load operation, e.g. loading a selection.

        'LoadContext' enters it once per operation, around the batch calls
            of all load plugins involved, e.g. to make the operation one
            undo step or to pause viewport updates.

        Args:
            operation (str): "load", "update", "remove" or "switch", e.g.
                to name the undo step. Calls load plugins make during the
                operation run in it, e.g. a switch that removes the old
                container is one "switch" operation.
        """
        yield

    def ls(self):
        """Deprecated variant of 'get_containers'.

        Todo:
            Remove when all usages are replaced.
        """

        return self.get_containers()


class IPublishHost(AbstractHost):
    """Functions related to new creation system in new publisher.

    New publisher is not storing information only about each created instance
    but also some global data. At this moment are data related only to context
    publish plugins but that can extend in future.
    """

    @staticmethod
    def get_missing_publish_methods(host):
        """Look for missing methods on "old type" host implementation.

        Method is used for validation of implemented functions related to
        new publish creation. Checks only existence of methods.

        Args:
            Union[ModuleType, AbstractHost]: Host module where to look for
                required methods.

        Returns:
            list[str]: Missing method implementations for new publisher
                workflow.
        """

        if isinstance(host, IPublishHost):
            return []

        required = [
            "get_context_data",
            "update_context_data",
            "get_context_title",
            "get_current_context",
        ]
        missing = []
        for name in required:
            if not hasattr(host, name):
                missing.append(name)
        return missing

    @staticmethod
    def validate_publish_methods(host):
        """Validate implemented methods of "old type" host.

        Args:
            Union[ModuleType, AbstractHost]: Host module to validate.

        Raises:
            MissingMethodsError: If there are missing methods on host
                implementation.
        """
        missing = IPublishHost.get_missing_publish_methods(host)
        if missing:
            raise MissingMethodsError(host, missing)

    @abstractmethod
    def get_context_data(self):
        """Get global data related to creation-publishing from workfile.

        These data are not related to any created instance but to whole
        publishing context. Not saving/returning them will cause that each
        reset of publishing resets all values to default ones.

        Context data can contain information about enabled/disabled publish
        plugins or other values that can be filled by artist.

        Returns:
            dict: Context data stored using 'update_context_data'.
        """

        pass

    @abstractmethod
    def update_context_data(self, data, changes):
        """Store global context data to workfile.

        Called when some values in context data has changed.

        Without storing the values in a way that 'get_context_data' would
        return them will each reset of publishing cause loose of filled values
        by artist. Best practice is to store values into workfile, if possible.

        Args:
            data (dict): New data as are.
            changes (dict): Only data that has been changed. Each value has
                tuple with '(<old>, <new>)' value.
        """

        pass


class INewPublisher(IPublishHost):
    """Legacy interface replaced by 'IPublishHost'.

    Deprecated:
        'INewPublisher' is replaced by 'IPublishHost' please change your
        imports.
        There is no "reasonable" way hot mark these classes as deprecated
        to show warning of wrong import. Deprecated since 3.14.* will be
        removed in 3.15.*
    """

    pass
